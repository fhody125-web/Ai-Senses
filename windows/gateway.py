#!/usr/bin/env python3
"""Local OpenAI-compatible media gateway for Crucible."""
from __future__ import annotations

import base64
import csv
import hashlib
import http.client
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes, urlsplit

ROOT = Path(__file__).resolve().parent
UPSTREAM_HOST = os.getenv("CRUCIBLE_HOST", "192.168.8.40")
UPSTREAM_PORT = int(os.getenv("CRUCIBLE_PORT", "8747"))
GATEWAY_HOST = os.getenv("GATEWAY_HOST", "0.0.0.0")
GATEWAY_PORT = int(os.getenv("GATEWAY_PORT", "8780"))
MAX_REQUEST_BYTES = int(os.getenv("MAX_REQUEST_BYTES", str(128 * 1024 * 1024)))
MAX_MEDIA_BYTES = int(os.getenv("MAX_MEDIA_BYTES", str(64 * 1024 * 1024)))
MAX_AUDIO_SECONDS = float(os.getenv("MAX_AUDIO_SECONDS", "300"))
MAX_VIDEO_SECONDS = float(os.getenv("MAX_VIDEO_SECONDS", "120"))
VIDEO_FPS = max(0.1, float(os.getenv("VIDEO_FPS", "4")))
VIDEO_MAX_FRAMES = max(2, int(os.getenv("VIDEO_MAX_FRAMES", os.getenv("VIDEO_FRAMES", "32"))))
MIN_VIDEO_FRAMES = max(2, int(os.getenv("MIN_VIDEO_FRAMES", "8")))
VIDEO_SCENE_THRESHOLD = max(0.0, float(os.getenv("VIDEO_SCENE_THRESHOLD", "0.30")))
VIDEO_SCENE_MAX = max(0, int(os.getenv("VIDEO_SCENE_MAX", "6")))
VIDEO_PARALLEL = max(1, int(os.getenv("VIDEO_PARALLEL", "4")))
VIDEO_WIDTH = max(160, int(os.getenv("VIDEO_WIDTH", "1280")))
AUDIO_WORDS_MAX = max(0, int(os.getenv("AUDIO_WORDS_MAX", "200")))
AUDIO_METADATA = os.getenv("AUDIO_METADATA", "1") == "1"
AUDIO_PITCH_MIN_RMS = max(0.0, float(os.getenv("AUDIO_PITCH_MIN_RMS", "0.02")))
AUDIO_PITCH_MIN_CONFIDENCE = max(0.0, float(os.getenv("AUDIO_PITCH_MIN_CONFIDENCE", "0.35")))
CACHE_MAX_ENTRIES = max(1, int(os.getenv("CACHE_MAX_ENTRIES", "32")))
CACHE_MAX_AGE_DAYS = max(1, int(os.getenv("CACHE_MAX_AGE_DAYS", "7")))
STAGE_TIMEOUT = float(os.getenv("STAGE_TIMEOUT", "120"))
UPSTREAM_TIMEOUT = float(os.getenv("UPSTREAM_TIMEOUT", "600"))
KEEPALIVE_SECONDS = float(os.getenv("KEEPALIVE_SECONDS", "5"))
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
CACHE_DIR = Path(os.getenv("CACHE_DIR", str(ROOT / "cache")))
MODELS_DIR = Path(os.getenv("MODELS_DIR", str(ROOT / "models")))
VAD_PATH = MODELS_DIR / "silero_vad.onnx"
YAMNET_PATH = MODELS_DIR / "yamnet.onnx"
YAMNET_LABELS_PATH = MODELS_DIR / "yamnet_class_map.csv"
AST_MODEL_PATH = MODELS_DIR / "ast" / "model_quantized.onnx"
AST_CONFIG_PATH = MODELS_DIR / "ast" / "config.json"
AST_PREPROCESSOR_PATH = MODELS_DIR / "ast" / "preprocessor_config.json"
AST_ENABLED = os.getenv("AUDIO_AST_ENABLED", "1") == "1"
WHISPER_DOWNLOAD_ROOT = MODELS_DIR / "whisper"
CACHE_VERSION = "v5"
SAMPLE_RATE = 16000


def log(event: str, **fields) -> None:
    record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
    print(json.dumps(record, ensure_ascii=False), flush=True)


class MediaError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "media_error", stage: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.stage = stage

    def payload(self) -> dict:
        return {"error": {"message": self.message, "type": self.code, **({"stage": self.stage} if self.stage else {})}}


@contextmanager
def stage_timeout(seconds: float, stage: str):
    """Interrupt a blocking model/subprocess stage on the main thread."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def expired(signum, frame):
        raise MediaError(f"{stage} timed out after {seconds:g}s", 504, "stage_timeout", stage)

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def run_command(args: list[str], stage: str, timeout: float = STAGE_TIMEOUT) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"{stage} timed out after {timeout:g}s", 504, "stage_timeout", stage) from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[-2000:].strip()
        raise MediaError(f"{stage} failed: {detail or f'exit code {result.returncode}'}", 422, "preprocessing_failed", stage)
    return result


def _kaldi_hz_to_mel(freq):
    import numpy as np
    return 1127.0 * np.log(1.0 + (freq / 700.0))


def _kaldi_mel_to_hz(mels):
    import numpy as np
    return 700.0 * (np.exp(mels / 1127.0) - 1.0)


def _create_triangular_filter_bank(fft_freqs, filter_freqs):
    import numpy as np
    filter_diff = np.diff(filter_freqs)
    slopes = np.expand_dims(filter_freqs, 0) - np.expand_dims(fft_freqs, 1)
    down_slopes = -slopes[:, :-2] / filter_diff[:-1]
    up_slopes = slopes[:, 2:] / filter_diff[1:]
    return np.maximum(np.zeros(1), np.minimum(down_slopes, up_slopes))


def _ast_mel_filters():
    import numpy as np
    num_frequency_bins = 257
    num_mel_filters = 128
    mel_min = _kaldi_hz_to_mel(20)
    mel_max = _kaldi_hz_to_mel(SAMPLE_RATE // 2)
    mel_freqs = np.linspace(mel_min, mel_max, num_mel_filters + 2)
    fft_bin_width = SAMPLE_RATE / ((num_frequency_bins - 1) * 2)
    fft_freqs = _kaldi_hz_to_mel(fft_bin_width * np.arange(num_frequency_bins))
    return _create_triangular_filter_bank(fft_freqs, mel_freqs)


def _ast_features(samples, filters, mean, std):
    import numpy as np
    waveform = np.squeeze(np.asarray(samples, dtype=np.float32))
    if waveform.ndim != 1 or waveform.size == 0:
        return np.zeros((1, 1024, 128), dtype=np.float32)
    if waveform.size < 400:
        waveform = np.pad(waveform, (0, 400 - waveform.size))
    waveform = waveform.astype(np.float64)
    window = np.hanning(400).astype(np.float64)
    frame_length = 400
    hop_length = 160
    fft_length = 512
    num_frames = max(1, int(1 + np.floor((waveform.size - frame_length) / hop_length)))
    spectrum = np.empty((num_frames, 257), dtype=np.complex64)
    buffer = np.zeros(fft_length, dtype=np.float64)
    for frame_index in range(num_frames):
        timestep = frame_index * hop_length
        buffer[:frame_length] = waveform[timestep:timestep + frame_length]
        buffer[:frame_length] -= buffer[:frame_length].mean()
        buffer[1:frame_length] -= 0.97 * buffer[:frame_length - 1]
        buffer[0] *= 1 - 0.97
        buffer[:frame_length] *= window
        spectrum[frame_index] = np.fft.rfft(buffer)
    power = np.abs(spectrum).astype(np.float64) ** 2
    power = power.T
    mel = np.maximum(1.192092955078125e-07, np.dot(filters.T, power))
    logmel = np.log(mel).T[:1024]
    padded = np.zeros((1024, 128), dtype=np.float64)
    padded[:logmel.shape[0]] = logmel
    normalized = (padded - mean) / (std * 2)
    return normalized.astype(np.float32)[None, ...]


def data_url_mime(url: str) -> str:
    if not isinstance(url, str) or not url.startswith("data:"):
        return ""
    return url[5:].split(",", 1)[0].split(";", 1)[0].lower()


def decode_data_url(url: str) -> tuple[str, bytes]:
    if not isinstance(url, str) or not url.startswith("data:"):
        raise MediaError("Only local data URLs are accepted for media; remote URLs are not fetched.", 400, "unsupported_media_url")
    try:
        header, data = url.split(",", 1)
    except ValueError as exc:
        raise MediaError("Malformed media data URL.", 400, "invalid_data_url") from exc
    mime = header[5:].split(";", 1)[0].lower() or "application/octet-stream"
    try:
        if ";base64" in header.lower():
            raw = base64.b64decode("".join(data.split()))
        else:
            raw = unquote_to_bytes(data)
    except Exception as exc:
        raise MediaError("Could not decode media data URL.", 400, "invalid_data_url") from exc
    return mime, raw


def format_mime(format_name: str) -> str:
    value = (format_name or "wav").lower().replace("x-", "")
    return {
        "wav": "audio/wav", "wave": "audio/wav", "vnd.wave": "audio/wav",
        "mp3": "audio/mpeg", "mpeg": "audio/mpeg", "ogg": "audio/ogg",
        "oga": "audio/ogg", "flac": "audio/flac", "m4a": "audio/mp4",
        "mp4": "audio/mp4", "aac": "audio/aac", "aiff": "audio/aiff",
    }.get(value, f"audio/{value or 'wav'}")


def mime_extension(mime: str) -> str:
    return {
        "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3", "audio/ogg": ".ogg", "audio/flac": ".flac",
        "audio/mp4": ".m4a", "audio/aac": ".aac", "video/mp4": ".mp4",
        "video/webm": ".webm", "video/quicktime": ".mov", "video/x-matroska": ".mkv",
    }.get(mime.lower(), ".media")


@dataclass
class MediaInput:
    kind: str
    mime: str
    data: bytes
    filename: str | None = None


def part_file_url(part: dict) -> str | None:
    file = part.get("file") if isinstance(part.get("file"), dict) else {}
    input_file = part.get("input_file") if isinstance(part.get("input_file"), dict) else {}
    for container in (file, input_file, part):
        for key in ("file_data", "file_url", "data", "url"):
            value = container.get(key)
            if isinstance(value, str):
                return value
            if isinstance(value, dict) and isinstance(value.get("url"), str):
                return value["url"]
    return None


def sniff_media(raw: bytes, filename: str | None = None) -> tuple[str, str] | None:
    if raw.startswith(b"RIFF") and raw[8:12] == b"WAVE":
        return "audio", "audio/wav"
    if raw.startswith(b"OggS"):
        return "audio", "audio/ogg"
    if raw.startswith(b"fLaC"):
        return "audio", "audio/flac"
    if raw.startswith(b"ID3") or (len(raw) > 1 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0):
        return "audio", "audio/mpeg"
    if len(raw) >= 12 and raw[4:8] == b"ftyp":
        return "video", "video/mp4"
    if raw.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", "video/webm"
    name = (filename or "").lower()
    for extension, kind, mime in (
        (".wav", "audio", "audio/wav"), (".mp3", "audio", "audio/mpeg"),
        (".ogg", "audio", "audio/ogg"), (".flac", "audio", "audio/flac"),
        (".mp4", "video", "video/mp4"), (".webm", "video", "video/webm"),
        (".mov", "video", "video/quicktime"), (".mkv", "video", "video/x-matroska"),
    ):
        if name.endswith(extension):
            return kind, mime
    return None


def generic_media_from_url(url: str | None, filename: str | None = None) -> MediaInput | None:
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    if data_url_mime(url) not in ("", "application/octet-stream", "binary/octet-stream"):
        return None
    _, raw = decode_data_url(url)
    detected = sniff_media(raw, filename)
    if detected is None:
        return None
    kind, mime = detected
    return MediaInput(kind, mime, raw, filename)


def media_from_part(part: dict) -> MediaInput | None:
    if not isinstance(part, dict):
        return None
    kind_hint = part.get("type")
    if kind_hint == "input_audio":
        audio = part.get("input_audio") if isinstance(part.get("input_audio"), dict) else {}
        data = audio.get("data") or part.get("audio_url") or part.get("data")
        if isinstance(data, dict):
            data = data.get("url") or data.get("data")
        if not isinstance(data, str):
            raise MediaError("input_audio is missing its data field.", 400, "invalid_audio_part")
        if data.startswith("data:"):
            mime, raw = decode_data_url(data)
        else:
            mime = format_mime(str(audio.get("format") or part.get("format") or "wav"))
            try:
                raw = base64.b64decode("".join(data.split()))
            except Exception as exc:
                raise MediaError("Could not decode input_audio base64 data.", 400, "invalid_audio_part") from exc
        return MediaInput("audio", mime, raw, part.get("filename"))
    if kind_hint == "input_video":
        video = part.get("input_video") if isinstance(part.get("input_video"), dict) else {}
        value = part.get("video_url") or video.get("video_url") or video.get("url") or video.get("data") or part.get("data") or part.get("url")
        if isinstance(value, dict):
            value = value.get("url") or value.get("data")
        if not isinstance(value, str):
            raise MediaError("input_video is missing its video data.", 400, "invalid_video_part")
        if value.startswith("data:"):
            mime, raw = decode_data_url(value)
        else:
            mime = "video/mp4"
            try:
                raw = base64.b64decode("".join(value.split()))
            except Exception as exc:
                raise MediaError("Could not decode input_video base64 data.", 400, "invalid_video_part") from exc
        return MediaInput("video", mime, raw, part.get("filename"))
    if kind_hint in ("audio_url", "video_url"):
        value = part.get(kind_hint)
        if isinstance(value, dict):
            url = value.get("url")
        else:
            url = value or part.get("url")
        if not isinstance(url, str):
            raise MediaError(f"{kind_hint} is missing its URL.", 400, "invalid_media_part")
        mime, raw = decode_data_url(url)
        kind = "audio" if kind_hint == "audio_url" or mime.startswith("audio/") else "video"
        return MediaInput(kind, mime, raw, part.get("filename"))
    if kind_hint in ("file", "input_file"):
        url = part_file_url(part)
        if not url or not url.startswith("data:"):
            return None
        mime, raw = decode_data_url(url)
        if mime.startswith("audio/"):
            return MediaInput("audio", mime, raw, part.get("filename"))
        if mime.startswith("video/"):
            return MediaInput("video", mime, raw, part.get("filename"))
        detected = sniff_media(raw, part.get("filename"))
        if detected is not None:
            kind, detected_mime = detected
            return MediaInput(kind, detected_mime, raw, part.get("filename"))
        return None
    if kind_hint == "image_url":
        value = part.get("image_url")
        url = value.get("url") if isinstance(value, dict) else value
        return generic_media_from_url(url, part.get("filename"))
    if kind_hint in ("audio", "video"):
        value = part.get("data") or part.get("url")
        if isinstance(value, dict):
            value = value.get("url") or value.get("data")
        if not isinstance(value, str):
            return None
        if value.startswith("data:"):
            mime, raw = decode_data_url(value)
        else:
            try:
                raw = base64.b64decode("".join(value.split()))
                mime = format_mime("wav") if kind_hint == "audio" else "video/mp4"
            except Exception as exc:
                raise MediaError(f"Could not decode {kind_hint} data.", 400, "invalid_media_part") from exc
        return MediaInput(kind_hint, mime, raw, part.get("filename"))
    return None


def part_kind_hint(part: dict) -> str | None:
    if not isinstance(part, dict):
        return None
    kind = part.get("type")
    if kind == "input_video":
        return "video"
    if kind == "input_audio" or kind in ("audio_url", "video_url", "audio", "video"):
        return kind
    if kind in ("file", "input_file", "image_url"):
        media = media_from_part(part)
        return media.kind if media is not None else None
    return None


def has_media_shape(payload: dict) -> bool:
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list):
        return False
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        if any(part_kind_hint(part) for part in message["content"]):
            return True
    return False


def payload_part_summary(payload: dict) -> list[dict]:
    summary = []
    for message in payload.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for part in message["content"]:
            if not isinstance(part, dict):
                continue
            item = {"type": part.get("type"), "keys": sorted(part.keys())}
            if isinstance(part.get("text"), str):
                item["text"] = part["text"][:160]
            if part.get("filename"):
                item["filename"] = part["filename"]
            for key in ("input_audio", "input_video", "audio_url", "video_url", "file", "input_file"):
                value = part.get(key)
                if isinstance(value, dict):
                    item[key] = sorted(value.keys())
            for key in ("image_url", "audio_url", "video_url"):
                value = part.get(key)
                if isinstance(value, dict):
                    value = value.get("url")
                if isinstance(value, str):
                    item[key + "_prefix"] = value[:100]
            if part.get("type") in ("file", "input_file"):
                url = part_file_url(part)
                if url:
                    item["file_url_prefix"] = url[:100]
            summary.append(item)
    return summary


def format_time(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_time_precise(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{int(hours):02d}:{int(minutes):02d}:{secs:05.2f}"
    return f"{int(minutes):02d}:{secs:05.2f}"


def merge_intervals(intervals: list[tuple[float, float]], gap: float = 0.25, minimum: float = 0.2) -> list[tuple[float, float]]:
    if not intervals:
        return []
    merged: list[list[float]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged if end - start >= minimum]


def complement_intervals(intervals: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    result = []
    cursor = 0.0
    for start, end in intervals:
        if start > cursor:
            result.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration:
        result.append((cursor, duration))
    return [(start, end) for start, end in result if end - start >= 0.4]


class ChunkedWriter:
    def __init__(self, handler: "GatewayHandler"):
        self.handler = handler
        self.lock = threading.Lock()
        self.closed = False

    def write(self, data: bytes) -> None:
        if not data:
            return
        with self.lock:
            if self.closed:
                return
            try:
                self.handler.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
                self.handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                self.closed = True

    def end(self) -> None:
        with self.lock:
            if self.closed:
                return
            try:
                self.handler.wfile.write(b"0\r\n\r\n")
                self.handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.closed = True


class Keepalive:
    def __init__(self, writer: ChunkedWriter, interval: float = KEEPALIVE_SECONDS):
        self.writer = writer
        self.interval = interval
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stopped.wait(self.interval):
            if self.writer.closed:
                return
            self.writer.write(b": keepalive\n\n")

    def stop(self) -> None:
        self.stopped.set()
        if self.thread:
            self.thread.join(timeout=2)


class MediaPipeline:
    def __init__(self):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._whisper = None
        self._vad = None
        self._yamnet = None
        self._ast = None
        self._labels: list[str] = []
        self.cleanup_cache()

    def _load_vad(self):
        if self._vad is None:
            import onnxruntime as ort
            self._vad = ort.InferenceSession(str(VAD_PATH), providers=["CPUExecutionProvider"], intra_op_num_threads=4, inter_op_num_threads=1)
        return self._vad

    def _load_yamnet(self):
        if self._yamnet is None:
            import onnxruntime as ort
            self._yamnet = ort.InferenceSession(str(YAMNET_PATH), providers=["CPUExecutionProvider"], intra_op_num_threads=4, inter_op_num_threads=1)
            with YAMNET_LABELS_PATH.open(newline="", encoding="utf-8") as handle:
                self._labels = [row["display_name"] for row in csv.DictReader(handle)]
        return self._yamnet, self._labels

    def _load_whisper(self):
        if self._whisper is None:
            from faster_whisper import WhisperModel
            self._whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", download_root=str(WHISPER_DOWNLOAD_ROOT), cpu_threads=4)
        return self._whisper

    def process(self, media: MediaInput, request_id: str) -> dict:
        started = time.monotonic()
        if len(media.data) > MAX_MEDIA_BYTES:
            raise MediaError(f"Media exceeds the {MAX_MEDIA_BYTES}-byte limit.", 413, "media_too_large")
        media_hash = hashlib.sha256(media.data).hexdigest()
        cache_config = "|".join([
            CACHE_VERSION, WHISPER_MODEL, str(VIDEO_FPS), str(VIDEO_MAX_FRAMES), str(MIN_VIDEO_FRAMES), str(VIDEO_WIDTH), str(int(AST_ENABLED)),
            str(VIDEO_SCENE_THRESHOLD), str(VIDEO_SCENE_MAX), str(VIDEO_PARALLEL), str(AUDIO_WORDS_MAX),
            str(int(AUDIO_METADATA)), str(AUDIO_PITCH_MIN_RMS), str(AUDIO_PITCH_MIN_CONFIDENCE), media.kind, media.mime,
        ])
        cache_key = hashlib.sha256((media_hash + cache_config).encode()).hexdigest()
        entry = CACHE_DIR / cache_key
        result_path = entry / "result.json"
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
                if result.get("media_hash") == media_hash:
                    self._touch(entry)
                    log("media_cache_hit", request_id=request_id, media_hash=media_hash, kind=media.kind)
                    return result
            except Exception:
                pass
        log("media_process_start", request_id=request_id, media_hash=media_hash, kind=media.kind, bytes=len(media.data))
        try:
            with tempfile.TemporaryDirectory(prefix="crucible-media-") as temp:
                workdir = Path(temp)
                if media.kind == "audio":
                    result = self._process_audio(media, workdir, request_id)
                    result["kind"] = "audio"
                else:
                    result = self._process_video(media, workdir, request_id)
                    result["kind"] = "video"
            result["media_hash"] = media_hash
            entry.mkdir(parents=True, exist_ok=True)
            temporary = entry / "result.json.tmp"
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, result_path)
            self._touch(entry)
            self.cleanup_cache()
            log("media_process_done", request_id=request_id, media_hash=media_hash, kind=media.kind, duration_ms=round((time.monotonic() - started) * 1000, 1))
            return result
        except MediaError as exc:
            log("media_process_error", request_id=request_id, media_hash=media_hash, kind=media.kind, message=exc.message, stage=exc.stage)
            raise
        except Exception as exc:
            log("media_process_error", request_id=request_id, media_hash=media_hash, kind=media.kind, error=repr(exc))
            raise MediaError(f"Media preprocessing failed: {exc}", 500, "preprocessing_failed") from exc

    def _touch(self, entry: Path) -> None:
        try:
            (entry / "meta.json").write_text(json.dumps({"last_used": time.time()}), encoding="utf-8")
        except OSError:
            pass

    def cleanup_cache(self) -> None:
        if not CACHE_DIR.exists():
            return
        entries = []
        for path in CACHE_DIR.iterdir():
            if not path.is_dir():
                continue
            last_used = path.stat().st_mtime
            try:
                last_used = json.loads((path / "meta.json").read_text(encoding="utf-8"))["last_used"]
            except Exception:
                pass
            entries.append((last_used, path))
        now = time.time()
        for last_used, path in entries:
            if now - last_used > CACHE_MAX_AGE_DAYS * 86400:
                import shutil
                shutil.rmtree(path, ignore_errors=True)
        entries = sorted((item for item in entries if item[1].exists()), key=lambda item: item[0])
        while len(entries) > CACHE_MAX_ENTRIES:
            _, path = entries.pop(0)
            import shutil
            shutil.rmtree(path, ignore_errors=True)

    def _write_input(self, media: MediaInput, workdir: Path) -> Path:
        path = workdir / ("input" + mime_extension(media.mime))
        path.write_bytes(media.data)
        return path

    def _read_wav(self, path: Path):
        import wave
        import numpy as np
        with wave.open(str(path), "rb") as handle:
            if handle.getframerate() != SAMPLE_RATE or handle.getnchannels() != 1 or handle.getsampwidth() != 2:
                raise MediaError("ffmpeg did not produce 16 kHz mono PCM WAV.", 422, "invalid_wav", "decode")
            raw = handle.readframes(handle.getnframes())
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0

    def _process_audio(self, media: MediaInput, workdir: Path, request_id: str) -> dict:
        input_path = self._write_input(media, workdir)
        wav_path = workdir / "audio.wav"
        with stage_timeout(STAGE_TIMEOUT, "ffmpeg_decode"):
            run_command(["ffmpeg", "-nostdin", "-y", "-i", str(input_path), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "wav", str(wav_path)], "ffmpeg_decode")
        samples = self._read_wav(wav_path)
        duration = len(samples) / SAMPLE_RATE
        if duration > MAX_AUDIO_SECONDS:
            raise MediaError(f"Audio duration {duration:.1f}s exceeds the {MAX_AUDIO_SECONDS:g}s limit.", 413, "audio_too_long", "decode")
        if duration <= 0:
            raise MediaError("The media contains no decodable audio samples.", 422, "empty_audio", "decode")
        speech, non_speech = self._vad_segments(samples)
        overall_features = self._audio_features(samples)
        transcript = []
        words = []
        language = None
        for start, end in speech:
            segment = samples[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
            transcription = self._transcribe(segment, start)
            transcript.extend(transcription["segments"])
            words.extend(transcription["words"])
            language = language or transcription.get("language")
        sounds = []
        for start, end in non_speech:
            segment = samples[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
            labels = self._classify(segment)
            if labels:
                sounds.append({"start": start, "end": end, "labels": labels, "features": self._audio_features(segment)})
        if not transcript and not sounds:
            labels = self._classify(samples)
            if labels:
                sounds.append({"start": 0.0, "end": duration, "labels": labels, "features": overall_features})
        word_count = len(words)
        stored_words = words[:AUDIO_WORDS_MAX] if AUDIO_WORDS_MAX else []
        metadata = {"duration": round(duration, 3), "word_count": word_count}
        if language:
            metadata["language"] = language
        if word_count > len(stored_words):
            metadata["words_truncated"] = True
        log("audio_pipeline_done", request_id=request_id, duration=round(duration, 3), speech_segments=len(speech), sound_segments=len(sounds), words=word_count, language=language or "unknown")
        return {"duration": duration, "transcript": transcript, "sounds": sounds, "words": stored_words, "language": language, "features": overall_features, "metadata": metadata}

    def _vad_segments(self, samples):
        import numpy as np
        with stage_timeout(STAGE_TIMEOUT, "silero_vad"):
            session = self._load_vad()
            state = np.zeros((2, 1, 128), dtype=np.float32)
            context = np.zeros((1, 64), dtype=np.float32)
            probabilities = []
            for start in range(0, len(samples), 512):
                chunk = samples[start:start + 512]
                if len(chunk) < 512:
                    chunk = np.pad(chunk, (0, 512 - len(chunk)))
                model_input = np.concatenate([context, chunk.reshape(1, -1)], axis=1)
                output, state = session.run(None, {"input": model_input, "state": state, "sr": np.array(SAMPLE_RATE, dtype=np.int64)})
                context = model_input[:, -64:]
                probabilities.append(float(output[0][0]))
        mask = [probability >= 0.5 for probability in probabilities]
        frame_seconds = 512 / SAMPLE_RATE
        raw_speech = []
        start = None
        for index, flag in enumerate(mask + [False]):
            if flag and start is None:
                start = index
            elif not flag and start is not None:
                raw_speech.append((start * frame_seconds, index * frame_seconds))
                start = None
        duration = len(samples) / SAMPLE_RATE
        speech = merge_intervals([(max(0, a - 0.1), min(duration, b + 0.1)) for a, b in raw_speech])
        if not speech:
            return [], [(0.0, duration)]
        return speech, complement_intervals(speech, duration)

    def _transcribe(self, segment, offset: float) -> dict:
        with stage_timeout(STAGE_TIMEOUT, "faster_whisper"):
            model = self._load_whisper()
            transcription = model.transcribe(segment, beam_size=1, vad_filter=False, condition_on_previous_text=False, word_timestamps=True)
            # faster-whisper 1.2 returns (segment_generator, info); older releases return the generator directly.
            segments, info = transcription if isinstance(transcription, tuple) else (transcription, None)
            result_segments = []
            words = []
            for item in segments:
                text = item.text.strip()
                if text:
                    result_segments.append({"start": offset + item.start, "end": offset + item.end, "text": text[:4000]})
                for word in getattr(item, "words", []) or []:
                    word_text = getattr(word, "word", "").strip()
                    if word_text:
                        words.append({"start": offset + word.start, "end": offset + word.end, "text": word_text})
            language = getattr(info, "language", None) if info is not None else None
            return {"segments": result_segments, "words": words, "language": language}

    def _audio_features(self, segment) -> dict:
        import numpy as np
        if segment is None or len(segment) == 0:
            return {}
        samples = np.asarray(segment, dtype=np.float32)
        peak = float(np.max(np.abs(samples)))
        rms = float(np.sqrt(np.mean(np.square(samples))))
        features = {
            "rms_db": round(20 * np.log10(max(rms, 1e-9)), 2),
            "peak_db": round(20 * np.log10(max(peak, 1e-9)), 2),
        }
        if len(samples) > 1:
            features["zcr_hz"] = round(float(np.mean(np.diff(np.signbit(samples)))) * SAMPLE_RATE / 2, 1)
        pitch, confidence = self._pitch_estimate(samples)
        if pitch > 0 and confidence >= AUDIO_PITCH_MIN_CONFIDENCE and rms >= AUDIO_PITCH_MIN_RMS:
            features["pitch_hz"] = round(pitch, 1)
            features["pitch_confidence"] = round(confidence, 3)
        return features

    def _pitch_estimate(self, segment):
        import numpy as np
        if len(segment) < 1600:
            return 0.0, 0.0
        samples = np.asarray(segment[:SAMPLE_RATE // 2], dtype=np.float32)
        samples = samples - samples.mean()
        count = len(samples)
        if count < 2:
            return 0.0, 0.0
        nfft = 1 << (2 * count - 1).bit_length()
        spectrum = np.fft.rfft(samples, nfft)
        autocorrelation = np.fft.irfft(spectrum * np.conj(spectrum), nfft)[:count]
        if autocorrelation[0] <= 0:
            return 0.0, 0.0
        min_lag = max(1, int(SAMPLE_RATE / 500))
        max_lag = min(count - 1, int(SAMPLE_RATE / 50))
        if max_lag <= min_lag:
            return 0.0, 0.0
        lag = min_lag + int(np.argmax(autocorrelation[min_lag:max_lag + 1]))
        confidence = float(autocorrelation[lag] / autocorrelation[0])
        return SAMPLE_RATE / lag, confidence

    def _classify_yamnet(self, segment) -> list[dict]:
        import numpy as np
        with stage_timeout(STAGE_TIMEOUT, "yamnet"):
            session, labels = self._load_yamnet()
            segment = segment[:30 * SAMPLE_RATE]
            if len(segment) == 0:
                return []
            score_frames = []
            for start in range(0, len(segment), 6 * SAMPLE_RATE):
                chunk = segment[start:start + 6 * SAMPLE_RATE]
                if len(chunk) < 6 * SAMPLE_RATE:
                    chunk = np.pad(chunk, (0, 6 * SAMPLE_RATE - len(chunk)))
                outputs = session.run(None, {"waveform": chunk.astype(np.float32)})
                scores = np.asarray(outputs[0])
                if scores.ndim == 1:
                    scores = scores.reshape(1, -1)
                score_frames.append(scores)
            if not score_frames:
                return []
            mean_scores = np.concatenate(score_frames, axis=0).mean(axis=0)
            count = min(len(mean_scores), len(labels))
            if count == 0:
                return []
            order = np.argsort(mean_scores[:count])[::-1]
            speech_labels = {"speech", "child speech, kid speaking", "conversation", "narration, monologue", "babbling", "speech synthesizer", "shout"}
            selected = []
            for index in order:
                label = labels[index]
                if label.lower() in speech_labels:
                    continue
                score = float(mean_scores[index])
                if score < 0.05 and selected:
                    continue
                selected.append({"label": label, "score": round(score, 3)})
                if len(selected) == 3:
                    break
            return selected

    def _load_ast(self):
        if self._ast is None:
            if not AST_MODEL_PATH.is_file() or not AST_CONFIG_PATH.is_file() or not AST_PREPROCESSOR_PATH.is_file():
                raise MediaError("AST sound classifier is not installed.", 503, "audio_classifier_unavailable")
            import onnxruntime as ort
            session = ort.InferenceSession(str(AST_MODEL_PATH), providers=["CPUExecutionProvider"], intra_op_num_threads=4, inter_op_num_threads=1)
            with AST_CONFIG_PATH.open(encoding="utf-8") as handle:
                config = json.load(handle)
            labels = [config["id2label"][str(index)] for index in range(len(config["id2label"]))]
            with AST_PREPROCESSOR_PATH.open(encoding="utf-8") as handle:
                preprocessor = json.load(handle)
            self._ast = (session, labels, _ast_mel_filters(), preprocessor)
        return self._ast

    def _classify_ast(self, segment) -> list[dict]:
        import numpy as np
        with stage_timeout(STAGE_TIMEOUT, "ast"):
            session, labels, filters, preprocessor = self._load_ast()
            samples = np.asarray(segment, dtype=np.float32)
            if samples.size == 0:
                return []
            chunk_size = 10 * SAMPLE_RATE
            logits = []
            for start in range(0, samples.size, chunk_size):
                features = _ast_features(samples[start:start + chunk_size], filters, preprocessor["mean"], preprocessor["std"])
                output = session.run(None, {"input_values": features})[0]
                logits.append(np.asarray(output)[0])
            if not logits:
                return []
            mean_logits = np.mean(np.stack(logits), axis=0)
            scores = 1.0 / (1.0 + np.exp(-np.clip(mean_logits, -80, 80)))
            order = np.argsort(scores)[::-1]
            speech_labels = {"speech", "child speech, kid speaking", "conversation", "narration, monologue", "babbling", "speech synthesizer", "shout"}
            selected = []
            for index in order:
                if index >= len(labels):
                    continue
                label = labels[index]
                if label.lower() in speech_labels:
                    continue
                score = float(scores[index])
                if score < 0.05 and selected:
                    continue
                selected.append({"label": label, "score": round(score, 3)})
                if len(selected) == 3:
                    break
            return selected

    def _classify(self, segment) -> list[dict]:
        if AST_ENABLED:
            try:
                labels = self._classify_ast(segment)
                if labels:
                    log("audio_classifier", model="ast", labels=len(labels))
                    return labels
            except Exception as exc:
                log("audio_classifier_fallback", error=repr(exc))
        return self._classify_yamnet(segment)

    def _probe(self, path: Path) -> dict:
        with stage_timeout(STAGE_TIMEOUT, "ffprobe"):
            result = run_command(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(path)], "ffprobe")
        try:
            return json.loads(result.stdout.decode("utf-8"))
        except Exception as exc:
            raise MediaError("ffprobe returned invalid metadata.", 422, "invalid_media_metadata", "ffprobe") from exc

    def _process_video(self, media: MediaInput, workdir: Path, request_id: str) -> dict:
        input_path = self._write_input(media, workdir)
        metadata = self._probe(input_path)
        try:
            duration = float(metadata.get("format", {}).get("duration", 0))
        except (TypeError, ValueError):
            duration = 0
        if duration <= 0:
            raise MediaError("Could not determine video duration.", 422, "invalid_video_duration", "ffprobe")
        if duration > MAX_VIDEO_SECONDS:
            raise MediaError(f"Video duration {duration:.1f}s exceeds the {MAX_VIDEO_SECONDS:g}s limit.", 413, "video_too_long", "ffprobe")
        sampling = self._plan_video_sampling(input_path, duration)
        frames = self._extract_frames(input_path, sampling["timestamps"], workdir)
        has_audio = any(stream.get("codec_type") == "audio" for stream in metadata.get("streams", []))
        if has_audio:
            audio_dir = workdir / "audio"
            audio_dir.mkdir()
            audio = self._process_audio(media, audio_dir, request_id)
        else:
            audio = {"duration": duration, "transcript": [], "sounds": [], "note": "No audio track detected."}
        contact_sheet = None
        if os.getenv("VIDEO_CONTACT_SHEET", "0") == "1":
            contact_sheet = self._contact_sheet(frames, duration)
        log("video_pipeline_done", request_id=request_id, duration=round(duration, 3), frames=len(frames), audio=has_audio, scene_changes=len(sampling.get("scene_changes", [])))
        return {"duration": duration, "frames": frames, "audio": audio, "contact_sheet": contact_sheet, "sampling": sampling}

    def _plan_video_sampling(self, input_path: Path, duration: float) -> dict:
        base_count = max(2, int(round(duration * VIDEO_FPS)) + 1)
        target_count = min(VIDEO_MAX_FRAMES, max(MIN_VIDEO_FRAMES, base_count))
        target_count = min(target_count, max(2, int(duration * 100) + 1))
        end_timestamp = max(0.0, duration - 0.05)
        uniform_times = [end_timestamp * index / (target_count - 1) for index in range(target_count)] if target_count > 1 else [0.0, end_timestamp]
        scene_changes = self._scene_change_times(input_path) if VIDEO_SCENE_MAX and duration > 0 else []
        scene_limit = max(0, min(VIDEO_SCENE_MAX, target_count - 2))
        chosen_scene = [item["timestamp"] for item in sorted(scene_changes, key=lambda item: item["score"], reverse=True)[:scene_limit]]
        priority = []
        seen = set()
        for timestamp in [0.0, end_timestamp] + chosen_scene:
            key = round(timestamp, 3)
            if key not in seen and 0 <= timestamp <= duration:
                priority.append(timestamp)
                seen.add(key)
        if len(priority) > target_count:
            priority = priority[:target_count]
        remaining = target_count - len(priority)
        candidates = [timestamp for timestamp in uniform_times if round(timestamp, 3) not in seen]
        if remaining > 0 and candidates:
            if remaining == 1:
                indices = [len(candidates) // 2]
            else:
                indices = [round(index * (len(candidates) - 1) / (remaining - 1)) for index in range(remaining)]
            for index in indices:
                timestamp = candidates[index]
                key = round(timestamp, 3)
                if key not in seen:
                    priority.append(timestamp)
                    seen.add(key)
        timestamps = sorted(priority)
        return {
            "timestamps": timestamps,
            "frame_count": len(timestamps),
            "fps": VIDEO_FPS,
            "max_frames": VIDEO_MAX_FRAMES,
            "scene_threshold": VIDEO_SCENE_THRESHOLD,
            "scene_changes": scene_changes,
            "mode": "adaptive+scene" if scene_changes else "adaptive",
        }

    def _scene_change_times(self, input_path: Path) -> list[dict]:
        if VIDEO_SCENE_THRESHOLD <= 0:
            return []
        command = ["ffmpeg", "-nostdin", "-y", "-i", str(input_path), "-vf", f"select='gt(scene,{VIDEO_SCENE_THRESHOLD})',metadata=print:file=-", "-an", "-f", "null", "-"]
        try:
            result = run_command(command, "ffmpeg_scene")
        except MediaError as exc:
            log("video_scene_detection_skipped", error=exc.message)
            return []
        text = (result.stdout + result.stderr).decode("utf-8", "replace")
        changes = []
        for match in re.finditer(r"pts_time:([0-9.]+)\s+lavfi\.scene_score=([0-9.]+)", text):
            timestamp = float(match.group(1))
            score = float(match.group(2))
            if timestamp > 0:
                changes.append({"timestamp": timestamp, "score": score})
        deduplicated = {}
        for item in changes:
            key = round(item["timestamp"], 3)
            if key not in deduplicated or item["score"] > deduplicated[key]["score"]:
                deduplicated[key] = item
        return sorted(deduplicated.values(), key=lambda item: item["timestamp"])

    def _extract_frames(self, input_path: Path, timestamps: list[float], workdir: Path) -> list[dict]:
        frame_dir = workdir / "frames"
        frame_dir.mkdir()

        def extract(item):
            index, timestamp = item
            output = frame_dir / f"frame_{index:02d}.jpg"
            try:
                run_command(["ffmpeg", "-nostdin", "-y", "-ss", f"{timestamp:.3f}", "-i", str(input_path), "-frames:v", "1", "-vf", f"scale=w='min({VIDEO_WIDTH},iw)':h=-2", "-q:v", "4", str(output)], "ffmpeg_frames")
            except MediaError:
                fallback = max(0.0, timestamp - 0.1)
                if fallback == timestamp:
                    raise
                run_command(["ffmpeg", "-nostdin", "-y", "-ss", f"{fallback:.3f}", "-i", str(input_path), "-frames:v", "1", "-vf", f"scale=w='min({VIDEO_WIDTH},iw)':h=-2", "-q:v", "4", str(output)], "ffmpeg_frames")
            if not output.exists() or output.stat().st_size == 0:
                raise MediaError(f"Could not extract video frame at {format_time_precise(timestamp)}.", 422, "frame_extraction_failed", "ffmpeg_frames")
            encoded = base64.b64encode(output.read_bytes()).decode("ascii")
            return {"timestamp": timestamp, "data_url": f"data:image/jpeg;base64,{encoded}"}

        workers = min(VIDEO_PARALLEL, max(1, len(timestamps)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(extract, enumerate(timestamps)))

    def _contact_sheet(self, frames: list[dict], duration: float) -> str | None:
        if not frames:
            return None
        from io import BytesIO
        from PIL import Image, ImageDraw
        columns = min(3, len(frames))
        rows = (len(frames) + columns - 1) // columns
        cell_w, cell_h, label_h = 320, 180, 24
        sheet = Image.new("RGB", (columns * cell_w, rows * (cell_h + label_h)), "white")
        draw = ImageDraw.Draw(sheet)
        for index, frame in enumerate(frames):
            raw = base64.b64decode(frame["data_url"].split(",", 1)[1])
            image = Image.open(BytesIO(raw)).convert("RGB")
            image.thumbnail((cell_w, cell_h))
            x, y = (index % columns) * cell_w, (index // columns) * (cell_h + label_h)
            sheet.paste(image, (x, y))
            draw.text((x + 4, y + cell_h + 4), f"Frame {index + 1} at {format_time_precise(frame['timestamp'])}", fill="black")
        output = BytesIO()
        sheet.save(output, format="JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def audio_parts(audio: dict) -> list[dict]:
    parts = []
    transcript = audio.get("transcript", [])
    sounds = audio.get("sounds", [])
    for item in transcript:
        parts.append({"type": "text", "text": f"[Audio transcript, {format_time(item['start'])}] {item['text']}"})
    for item in sounds:
        labels = ", ".join(f"{entry['label']} ({entry['score']:.2f})" for entry in item.get("labels", []))
        features = item.get("features") or {}
        extras = []
        if "rms_db" in features:
            extras.append(f"RMS {features['rms_db']} dB")
        if "zcr_hz" in features:
            extras.append(f"ZCR {features['zcr_hz']} Hz")
        if "pitch_hz" in features:
            extras.append(f"pitch {features['pitch_hz']} Hz")
        detail = f"; {', '.join(extras)}" if extras else ""
        parts.append({"type": "text", "text": f"[Audio description] {format_time(item['start'])}-{format_time(item['end'])}: {labels or 'non-speech sound'}{detail}"})
    words = audio.get("words") or []
    if words:
        word_text = " ".join(f"{item['text']}@{format_time_precise(item['start'])}" for item in words)
        parts.append({"type": "text", "text": f"[Audio words with timestamps] {word_text}"})
    timeline = []
    for item in transcript:
        timeline.append(f"speech {format_time_precise(item['start'])}-{format_time_precise(item['end'])}")
    for item in sounds:
        timeline.append(f"sound {format_time_precise(item['start'])}-{format_time_precise(item['end'])}")
    if timeline:
        parts.append({"type": "text", "text": "[Audio timeline] " + "; ".join(timeline)})
    if audio.get("note"):
        parts.append({"type": "text", "text": f"[Audio description] {audio['note']}"})
    if not parts:
        parts.append({"type": "text", "text": "[Audio description] No speech or confident sound labels recognized."})
    if AUDIO_METADATA:
        metadata = audio.get("metadata") or {}
        features = audio.get("features") or {}
        details = []
        if metadata.get("language"):
            details.append(f"language={metadata['language']}")
        if "word_count" in metadata:
            details.append(f"words={metadata['word_count']}")
        if metadata.get("words_truncated"):
            details.append("words_truncated=true")
        if "rms_db" in features:
            details.append(f"RMS {features['rms_db']} dB")
        if details:
            parts.append({"type": "text", "text": "[Audio metadata] " + "; ".join(details)})
    parts.append({"type": "text", "text": "[Audio pipeline] Local VAD, speech transcription, and sound classification; no native audio understanding."})
    return parts


def result_to_parts(result: dict) -> list[dict]:
    if result.get("kind") == "audio":
        return audio_parts(result)
    frames = result.get("frames", [])
    sampling = result.get("sampling") or {}
    scene_changes = sampling.get("scene_changes") or []
    header = f"[Video sampling] Sampled {len(frames)} frames from a {result.get('duration', 0):.1f}s video using adaptive timing (target {sampling.get('fps', VIDEO_FPS):g} fps, max {sampling.get('max_frames', VIDEO_MAX_FRAMES)}); scene changes detected: {len(scene_changes)}; this is not a full frame-by-frame review."
    if scene_changes:
        scene_text = ", ".join(format_time_precise(item["timestamp"]) for item in scene_changes)
        header += f" Scene-change frames at {scene_text}."
    parts = [{"type": "text", "text": header}]
    if result.get("contact_sheet"):
        parts.append({"type": "text", "text": "[Video contact sheet] Timestamp-labeled contact sheet of the sampled frames."})
        parts.append({"type": "image_url", "image_url": {"url": result["contact_sheet"]}})
        for index, frame in enumerate(frames):
            parts.append({"type": "text", "text": f"[Video frame, {format_time_precise(frame['timestamp'])}] Frame {index + 1} is shown in the contact sheet."})
    else:
        for index, frame in enumerate(frames):
            parts.append({"type": "text", "text": f"[Video frame, {format_time_precise(frame['timestamp'])}] Frame {index + 1} of {len(frames)}."})
            parts.append({"type": "image_url", "image_url": {"url": frame["data_url"]}})
    parts.extend(audio_parts(result.get("audio", {})))
    return parts


def rewrite_media(payload: dict, pipeline: MediaPipeline, request_id: str) -> tuple[dict, bool]:
    changed = False
    for message in payload.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        content = []
        for part in message["content"]:
            media = media_from_part(part)
            if media is None:
                content.append(part)
                continue
            changed = True
            content.extend(result_to_parts(pipeline.process(media, request_id)))
        message["content"] = content
    return payload, changed


def omni_packet(payload: dict, pipeline: MediaPipeline, request_id: str) -> dict:
    """Build a harness-neutral packet without calling the upstream model."""
    parts = []
    containers = []
    if isinstance(payload.get("messages"), list):
        containers.extend(payload["messages"])
    if isinstance(payload.get("input"), list):
        containers.extend(payload["input"])
    for message in containers:
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for part in message["content"]:
            media = media_from_part(part)
            if media is None:
                parts.append(part)
                continue
            parts.extend(result_to_parts(pipeline.process(media, request_id)))
    return {"object": "omni.media_packet", "parts": parts}


GEMINI_STATUS = {
    400: "INVALID_ARGUMENT",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    413: "INVALID_ARGUMENT",
    422: "INVALID_ARGUMENT",
    429: "RESOURCE_EXHAUSTED",
    500: "INTERNAL",
    502: "UNAVAILABLE",
    503: "UNAVAILABLE",
    504: "DEADLINE_EXCEEDED",
}


def gemini_error_payload(message: str, status: int = 400, code: int | None = None) -> dict:
    status = int(status)
    return {"error": {"code": int(code if code is not None else status), "message": message, "status": GEMINI_STATUS.get(status, "UNKNOWN")}}


def gemini_media_from_inline(inline: dict) -> MediaInput | None:
    if not isinstance(inline, dict):
        return None
    mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower()
    data = inline.get("data")
    if not isinstance(data, str):
        raise MediaError("inlineData is missing base64 data.", 400, "invalid_media_part")
    try:
        raw = base64.b64decode("".join(data.split()))
    except Exception as exc:
        raise MediaError("Could not decode inlineData base64 data.", 400, "invalid_media_part") from exc
    if mime.startswith("audio/"):
        return MediaInput("audio", mime, raw)
    if mime.startswith("video/"):
        return MediaInput("video", mime, raw)
    return None


def gemini_inline_to_parts(inline: dict) -> list[dict]:
    if not isinstance(inline, dict):
        return []
    mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower() or "application/octet-stream"
    data = inline.get("data")
    if not isinstance(data, str):
        return []
    if mime.startswith("image/"):
        return [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}]
    if mime.startswith("text/"):
        try:
            text = base64.b64decode("".join(data.split())).decode("utf-8", "replace")
        except Exception:
            text = ""
        return [{"type": "text", "text": text}]
    if mime == "application/pdf":
        return [{"type": "text", "text": "[PDF attachment omitted by the media gateway; convert it to images or text first.]"}]
    return []


def gemini_part_to_openai_parts(part: dict, pipeline: MediaPipeline, request_id: str) -> list[dict]:
    if not isinstance(part, dict):
        return []
    if isinstance(part.get("text"), str) and not part.get("thought"):
        return [{"type": "text", "text": part["text"]}]
    inline = part.get("inlineData") if isinstance(part.get("inlineData"), dict) else part.get("inline_data")
    if isinstance(inline, dict):
        mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower()
        if mime.startswith(("audio/", "video/")):
            media = gemini_media_from_inline(inline)
            if media is not None:
                return result_to_parts(pipeline.process(media, request_id))
        return gemini_inline_to_parts(inline)
    file_data = part.get("fileData") if isinstance(part.get("fileData"), dict) else part.get("file_data")
    if isinstance(file_data, dict):
        uri = file_data.get("fileUri") or file_data.get("file_uri")
        if isinstance(uri, str) and uri.startswith("data:"):
            mime = data_url_mime(uri)
            if mime.startswith(("audio/", "video/")):
                _, raw = decode_data_url(uri)
                media = MediaInput("audio" if mime.startswith("audio/") else "video", mime, raw)
                return result_to_parts(pipeline.process(media, request_id))
            if mime.startswith("image/"):
                return [{"type": "image_url", "image_url": {"url": uri}}]
        return [{"type": "text", "text": "[Remote file attachment is not fetched by the media gateway.]"}]
    return []


def gemini_tool_choice(tool_config) -> str | dict | None:
    if not isinstance(tool_config, dict):
        return None
    config = tool_config.get("functionCallingConfig") or tool_config.get("function_calling_config")
    if not isinstance(config, dict):
        return None
    mode = str(config.get("mode") or "").upper()
    if mode == "AUTO":
        return "auto"
    if mode == "NONE":
        return "none"
    if mode == "ANY":
        allowed = config.get("allowedFunctionNames") or config.get("allowed_function_names")
        if isinstance(allowed, list) and len(allowed) == 1 and isinstance(allowed[0], str):
            return {"type": "function", "function": {"name": allowed[0]}}
        return "required"
    return None


def gemini_request_to_openai(payload: dict, model: str, pipeline: MediaPipeline, request_id: str, stream: bool = True) -> dict:
    contents = payload.get("contents") if isinstance(payload, dict) else None
    if not isinstance(contents, list):
        raise MediaError("Gemini request must contain a contents array.", 400, "invalid_json")
    messages = []
    system = payload.get("systemInstruction") or payload.get("system_instruction")
    if isinstance(system, dict):
        system_texts = [part["text"] for part in system.get("parts", []) or [] if isinstance(part, dict) and isinstance(part.get("text"), str)]
        if system_texts:
            messages.append({"role": "system", "content": "\n".join(system_texts)})
    pending_media_parts = []
    for item in contents:
        if not isinstance(item, dict):
            continue
        role = item.get("role") or "user"
        parts = item.get("parts") if isinstance(item.get("parts"), list) else []
        if role == "model":
            texts = []
            tool_calls = []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if isinstance(part.get("text"), str) and not part.get("thought"):
                    texts.append(part["text"])
                call = part.get("functionCall") if isinstance(part.get("functionCall"), dict) else part.get("function_call")
                if isinstance(call, dict):
                    name = call.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    args = call.get("args")
                    if not isinstance(args, dict):
                        args = {} if args is None else {"value": args}
                    tool_calls.append({
                        "id": call.get("id") or f"call_{uuid.uuid4().hex[:24]}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False, separators=(",", ":"))},
                    })
            if tool_calls:
                messages.append({"role": "assistant", "content": "\n".join(texts) if texts else None, "tool_calls": tool_calls})
            elif texts:
                messages.append({"role": "assistant", "content": "\n".join(texts)})
            continue
        content_parts = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            response_part = part.get("functionResponse") if isinstance(part.get("functionResponse"), dict) else part.get("function_response")
            if isinstance(response_part, dict):
                name = response_part.get("name") or "tool"
                response = response_part.get("response")
                if isinstance(response, dict) and isinstance(response.get("content"), str):
                    tool_content = response["content"]
                elif isinstance(response, str):
                    tool_content = response
                else:
                    tool_content = json.dumps(response if response is not None else {}, ensure_ascii=False)
                messages.append({"role": "tool", "tool_call_id": response_part.get("id") or name, "content": tool_content})
                for extra in response_part.get("parts") or []:
                    if isinstance(extra, dict):
                        pending_media_parts.extend(gemini_part_to_openai_parts(extra, pipeline, request_id))
                continue
            content_parts.extend(gemini_part_to_openai_parts(part, pipeline, request_id))
        if pending_media_parts:
            content_parts = pending_media_parts + content_parts
            pending_media_parts = []
        if content_parts:
            messages.append({"role": "user", "content": content_parts})
    if pending_media_parts:
        messages.append({"role": "user", "content": pending_media_parts})
    if not messages:
        raise MediaError("Gemini request contains no messages.", 400, "invalid_json")
    result = {"model": model, "messages": messages, "stream": bool(stream)}
    if stream:
        result["stream_options"] = {"include_usage": True}
    tools = []
    for group in payload.get("tools") or []:
        if not isinstance(group, dict):
            continue
        declarations = group.get("functionDeclarations") or group.get("function_declarations") or []
        for decl in declarations:
            if not isinstance(decl, dict):
                continue
            name = decl.get("name")
            if not isinstance(name, str) or not name:
                continue
            parameters = decl.get("parametersJsonSchema") or decl.get("parameters_json_schema") or decl.get("parameters") or {"type": "object", "properties": {}}
            tools.append({"type": "function", "function": {"name": name, "description": decl.get("description") or "", "parameters": parameters}})
    if tools:
        result["tools"] = tools
    tool_choice = gemini_tool_choice(payload.get("toolConfig") or payload.get("tool_config"))
    if tool_choice is not None:
        result["tool_choice"] = tool_choice
    generation = payload.get("generationConfig") or payload.get("generation_config") or {}
    if isinstance(generation, dict):
        mapping = {
            "maxOutputTokens": "max_tokens", "max_output_tokens": "max_tokens",
            "temperature": "temperature", "topP": "top_p", "top_p": "top_p",
            "topK": "top_k", "top_k": "top_k", "stopSequences": "stop",
            "stop_sequences": "stop", "presencePenalty": "presence_penalty",
            "presence_penalty": "presence_penalty", "frequencyPenalty": "frequency_penalty",
            "frequency_penalty": "frequency_penalty", "seed": "seed",
            "candidateCount": "n", "candidate_count": "n",
        }
        for source, target in mapping.items():
            if source in generation and generation[source] is not None:
                result[target] = generation[source]
    return result


def gemini_payload_summary(payload: dict) -> dict:
    contents = []
    for item in payload.get("contents") or []:
        if not isinstance(item, dict):
            continue
        parts = []
        for part in item.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if "text" in part:
                parts.append({"type": "text", "chars": len(part.get("text") or "")})
            elif "inlineData" in part or "inline_data" in part:
                inline = part.get("inlineData") or part.get("inline_data") or {}
                parts.append({"type": "inlineData", "mime": inline.get("mimeType") or inline.get("mime_type"), "base64_chars": len(inline.get("data") or "")})
            elif "functionCall" in part or "function_call" in part:
                parts.append({"type": "functionCall"})
            elif "functionResponse" in part or "function_response" in part:
                parts.append({"type": "functionResponse"})
            else:
                parts.append({"type": "other", "keys": sorted(part.keys())})
        contents.append({"role": item.get("role"), "parts": parts})
    declarations = 0
    for group in payload.get("tools") or []:
        if isinstance(group, dict):
            declarations += len(group.get("functionDeclarations") or group.get("function_declarations") or [])
    generation = payload.get("generationConfig") or payload.get("generation_config")
    return {"contents": contents, "tools": declarations, "generationConfig": sorted(generation.keys()) if isinstance(generation, dict) else []}


def gemini_usage_metadata(usage) -> dict | None:
    if not isinstance(usage, dict) or not usage:
        return None
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    reasoning = int(details.get("reasoning_tokens") or 0)
    candidates = max(completion - reasoning, 0)
    metadata = {
        "promptTokenCount": prompt,
        "candidatesTokenCount": candidates,
        "totalTokenCount": int(usage.get("total_tokens") or prompt + completion),
    }
    if reasoning:
        metadata["thoughtsTokenCount"] = reasoning
    prompt_details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    cached = int(prompt_details.get("cached_tokens") or 0)
    if cached:
        metadata["cachedContentTokenCount"] = cached
    return metadata


def gemini_finish_reason(finish_reason, has_tools: bool = False) -> str:
    value = str(finish_reason or "").lower()
    if value == "length":
        return "MAX_TOKENS"
    if value in ("content_filter", "safety"):
        return "SAFETY"
    return "STOP"


def gemini_parse_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {"_raw": raw}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


class GeminiStreamTranslator:
    def __init__(self, model: str):
        self.model = model
        self.finish_reason = None
        self.usage = None
        self.tool_calls: dict[int, dict] = {}

    def _text_event(self, text: str, thought: bool = False) -> dict:
        part = {"text": text}
        if thought:
            part["thought"] = True
        return {"candidates": [{"content": {"role": "model", "parts": [part]}, "index": 0}]}

    def feed(self, obj) -> list[dict]:
        events = []
        if not isinstance(obj, dict):
            return events
        usage = obj.get("usage")
        if isinstance(usage, dict) and usage:
            self.usage = usage
        for choice in obj.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                events.append(self._text_event(reasoning, thought=True))
            content = delta.get("content")
            if isinstance(content, str) and content:
                events.append(self._text_event(content))
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                index = call.get("index", 0)
                slot = self.tool_calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if call.get("id"):
                    slot["id"] = call["id"]
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                if isinstance(function.get("name"), str) and function["name"]:
                    slot["name"] += function["name"]
                if isinstance(function.get("arguments"), str):
                    slot["arguments"] += function["arguments"]
            if choice.get("finish_reason") is not None:
                self.finish_reason = choice["finish_reason"]
        return events

    def _tool_parts(self) -> list[dict]:
        parts = []
        for index in sorted(self.tool_calls):
            slot = self.tool_calls[index]
            if not slot["name"]:
                continue
            parts.append({"functionCall": {
                "id": slot["id"] or f"call_{uuid.uuid4().hex[:24]}",
                "name": slot["name"],
                "args": gemini_parse_arguments(slot["arguments"]),
            }})
        return parts

    def finish(self) -> list[dict]:
        events = []
        tool_parts = self._tool_parts()
        if tool_parts:
            events.append({"candidates": [{"content": {"role": "model", "parts": tool_parts}, "index": 0}]})
        event = {
            "candidates": [{
                "content": {"role": "model", "parts": []},
                "finishReason": gemini_finish_reason(self.finish_reason, bool(tool_parts)),
                "index": 0,
            }],
            "modelVersion": self.model,
        }
        metadata = gemini_usage_metadata(self.usage)
        if metadata:
            event["usageMetadata"] = metadata
        events.append(event)
        return events


def openai_response_to_gemini(data: dict, model: str) -> dict:
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise MediaError("Crucible returned no choices.", 502, "upstream_error")
    message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
    parts = []
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    if isinstance(reasoning, str) and reasoning:
        parts.append({"text": reasoning, "thought": True})
    content = message.get("content")
    if isinstance(content, str) and content:
        parts.append({"text": content})
    has_tools = False
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        parts.append({"functionCall": {
            "id": call.get("id") or f"call_{uuid.uuid4().hex[:24]}",
            "name": name,
            "args": gemini_parse_arguments(function.get("arguments")),
        }})
        has_tools = True
    response = {
        "candidates": [{
            "content": {"role": "model", "parts": parts},
            "finishReason": gemini_finish_reason(choices[0].get("finish_reason"), has_tools),
            "index": 0,
        }],
        "modelVersion": model,
    }
    metadata = gemini_usage_metadata(data.get("usage"))
    if metadata:
        response["usageMetadata"] = metadata
    return response


def openai_sse_data(line: bytes):
    text = line.decode("utf-8", "replace").strip()
    if not text.startswith("data:"):
        return None
    data = text[5:].strip()
    if data == "[DONE]":
        return "[DONE]"
    try:
        return json.loads(data)
    except Exception:
        return None


PIPELINE = MediaPipeline()


def filtered_request_headers(headers) -> dict:
    skipped = {"host", "content-length", "connection", "transfer-encoding", "accept-encoding", "expect"}
    result = {key: value for key, value in headers.items() if key.lower() not in skipped}
    result["Accept-Encoding"] = "identity"
    return result


def filtered_response_headers(headers) -> list[tuple[str, str]]:
    skipped = {"content-length", "transfer-encoding", "connection", "keep-alive", "server", "date"}
    return [(key, value) for key, value in headers.items() if key.lower() not in skipped]


def open_upstream(method: str, path: str, body: bytes | None, headers):
    connection = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=UPSTREAM_TIMEOUT)
    connection.request(method, path, body=body, headers=filtered_request_headers(headers))
    return connection, connection.getresponse()


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_media_error(self, error: MediaError, writer: ChunkedWriter | None = None) -> None:
        if writer is not None:
            data = json.dumps(error.payload(), ensure_ascii=False)
            writer.write(f"event: error\ndata: {data}\n\n".encode("utf-8"))
            writer.end()
        else:
            self.send_json(error.status, error.payload())

    def start_sse(self, status: int = 200, headers=None, keepalive_enabled: bool = True) -> tuple[ChunkedWriter, Keepalive]:
        self.send_response(status)
        if headers is not None:
            for key, value in filtered_response_headers(headers):
                if key.lower() != "content-type":
                    self.send_header(key, value)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        writer = ChunkedWriter(self)
        keepalive = Keepalive(writer)
        if keepalive_enabled:
            keepalive.start()
        return writer, keepalive

    def proxy_raw(self, method: str, path: str, body: bytes | None, stream: bool = False) -> None:
        connection = None
        writer = None
        keepalive = None
        try:
            connection, response = open_upstream(method, path, body, self.headers)
            is_sse = stream and response.getheader("Content-Type", "").lower().startswith("text/event-stream")
            if is_sse:
                writer, keepalive = self.start_sse(response.status, response.headers, keepalive_enabled=False)
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    writer.write(chunk)
                keepalive.stop()
                writer.end()
            else:
                data = response.read()
                self.send_response(response.status)
                for key, value in filtered_response_headers(response.headers):
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except (OSError, http.client.HTTPException) as exc:
            error = MediaError(f"Crucible upstream error: {exc}", 502, "upstream_error")
            if writer is not None:
                if keepalive:
                    keepalive.stop()
                self.send_media_error(error, writer)
            else:
                self.send_json(error.status, error.payload())
        finally:
            if keepalive:
                keepalive.stop()
            if writer:
                writer.end()
            if connection:
                connection.close()

    def proxy_rewritten_stream(self, body: bytes, writer: ChunkedWriter, keepalive: Keepalive) -> None:
        # Keepalive is only for preprocessing; injecting it into upstream SSE can split a partial JSON line.
        keepalive.stop()
        connection = None
        try:
            connection, response = open_upstream("POST", "/v1/chat/completions", body, self.headers)
            if response.status == 200 and response.getheader("Content-Type", "").lower().startswith("text/event-stream"):
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    writer.write(chunk)
            else:
                data = response.read().decode("utf-8", "replace")[-2000:]
                error = MediaError(f"Crucible returned HTTP {response.status}: {data}", response.status if response.status >= 400 else 502, "upstream_error")
                self.send_media_error(error, writer)
                return
        except (OSError, http.client.HTTPException) as exc:
            self.send_media_error(MediaError(f"Crucible upstream error: {exc}", 502, "upstream_error"), writer)
        finally:
            keepalive.stop()
            writer.end()
            if connection:
                connection.close()

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self.send_json(200, {"status": "ok", "service": "crucible-media-gateway", "upstream": f"http://{UPSTREAM_HOST}:{UPSTREAM_PORT}/v1", "cache_dir": str(CACHE_DIR), "models_loaded": {"whisper": PIPELINE._whisper is not None, "silero_vad": PIPELINE._vad is not None, "yamnet": PIPELINE._yamnet is not None}})
            return
        if path == "/v1/models":
            self.proxy_raw("GET", path, None)
            return
        self.send_json(404, {"error": {"message": "Not found", "type": "not_found"}})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/v1/omni/packet":
            self.do_omni_packet()
            return
        gemini_match = re.match(r"^/(?:v1beta/)?models/(.+):(streamGenerateContent|generateContent)$", path)
        if gemini_match:
            self.do_gemini(unquote(gemini_match.group(1)), gemini_match.group(2))
            return
        if path != "/v1/chat/completions":
            self.send_json(404, {"error": {"message": "Not found", "type": "not_found"}})
            return
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > MAX_REQUEST_BYTES:
                raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
            if length > 0:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise MediaError("Request body ended before Content-Length.", 400, "incomplete_request")
            else:
                raw = self.rfile.read(MAX_REQUEST_BYTES + 1)
                if len(raw) > MAX_REQUEST_BYTES:
                    raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
            try:
                payload = json.loads(raw)
            except Exception as exc:
                raise MediaError(f"Invalid JSON request: {exc}", 400, "invalid_json") from exc
            if not isinstance(payload, dict):
                raise MediaError("Chat request must be a JSON object.", 400, "invalid_json")
            if len(raw) > 10000:
                log("payload_shape", request_id=request_id, bytes=len(raw), parts=payload_part_summary(payload))
            stream = bool(payload.get("stream"))
            if not has_media_shape(payload):
                log("proxy_passthrough", request_id=request_id, stream=stream, bytes=len(raw))
                self.proxy_raw("POST", "/v1/chat/completions", raw, stream)
                log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1))
                return
            writer = keepalive = None
            if stream:
                writer, keepalive = self.start_sse()
            try:
                rewritten, _ = rewrite_media(payload, PIPELINE, request_id)
                encoded = json.dumps(rewritten, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if stream:
                    self.proxy_rewritten_stream(encoded, writer, keepalive)
                else:
                    self.proxy_raw("POST", "/v1/chat/completions", encoded, False)
            except MediaError as error:
                if writer is not None:
                    if keepalive:
                        keepalive.stop()
                    self.send_media_error(error, writer)
                else:
                    self.send_json(error.status, error.payload())
            except Exception as exc:
                if writer is not None:
                    if keepalive:
                        keepalive.stop()
                    self.send_media_error(MediaError(f"Media preprocessing failed: {exc}", 500, "preprocessing_failed"), writer)
                else:
                    raise
            log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1), media=True, stream=stream)
        except MediaError as error:
            self.send_json(error.status, error.payload())
        except Exception as exc:
            log("request_error", request_id=request_id, error=repr(exc))
            self.send_json(500, {"error": {"message": f"Gateway error: {exc}", "type": "gateway_error"}})


    def read_gemini_json(self) -> tuple[bytes, dict]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > MAX_REQUEST_BYTES:
            raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
        if length > 0:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise MediaError("Request body ended before Content-Length.", 400, "incomplete_request")
        else:
            raw = self.rfile.read(MAX_REQUEST_BYTES + 1)
            if len(raw) > MAX_REQUEST_BYTES:
                raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
        try:
            payload = json.loads(raw)
        except Exception as exc:
            raise MediaError(f"Invalid JSON request: {exc}", 400, "invalid_json") from exc
        if not isinstance(payload, dict):
            raise MediaError("Gemini request must be a JSON object.", 400, "invalid_json")
        return raw, payload

    def write_gemini_event(self, writer: ChunkedWriter, event: dict) -> None:
        writer.write(("data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))

    def send_gemini_error(self, status: int, message: str, writer: ChunkedWriter | None = None) -> None:
        payload = gemini_error_payload(message, status)
        if writer is not None:
            try:
                self.write_gemini_event(writer, payload)
            finally:
                writer.end()
        else:
            self.send_json(status, payload)

    def do_gemini(self, model: str, action: str) -> None:
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        streaming = action == "streamGenerateContent"
        writer = keepalive = connection = None
        try:
            try:
                raw, payload = self.read_gemini_json()
            except MediaError as error:
                self.send_gemini_error(error.status, error.message)
                return
            if len(raw) > 10000:
                log("gemini_payload_shape", request_id=request_id, bytes=len(raw), summary=gemini_payload_summary(payload))
            if streaming:
                writer, keepalive = self.start_sse()
            try:
                openai_payload = gemini_request_to_openai(payload, model, PIPELINE, request_id, stream=streaming)
            except MediaError as error:
                if keepalive:
                    keepalive.stop()
                self.send_gemini_error(error.status, error.message, writer)
                return
            encoded = json.dumps(openai_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if keepalive:
                keepalive.stop()
            try:
                connection, response = open_upstream("POST", "/v1/chat/completions", encoded, {"Content-Type": "application/json", "Accept": "text/event-stream" if streaming else "application/json"})
            except (OSError, http.client.HTTPException) as exc:
                self.send_gemini_error(502, f"Crucible upstream error: {exc}", writer)
                return
            if response.status != 200:
                detail = response.read().decode("utf-8", "replace")[-2000:]
                status = response.status if response.status >= 400 else 502
                self.send_gemini_error(status, f"Crucible returned HTTP {response.status}: {detail}", writer)
                return
            if streaming:
                content_type = (response.getheader("Content-Type") or "").lower()
                if not content_type.startswith("text/event-stream"):
                    data = response.read()
                    try:
                        obj = json.loads(data)
                    except Exception:
                        obj = None
                    if isinstance(obj, dict) and obj.get("choices"):
                        self.write_gemini_event(writer, openai_response_to_gemini(obj, model))
                        writer.end()
                    else:
                        self.send_gemini_error(502, f"Crucible returned a non-SSE response: {data.decode('utf-8', 'replace')[-1000:]}", writer)
                    return
                translator = GeminiStreamTranslator(model)
                while True:
                    line = response.readline()
                    if not line:
                        break
                    obj = openai_sse_data(line)
                    if obj == "[DONE]":
                        break
                    if isinstance(obj, dict):
                        for event in translator.feed(obj):
                            self.write_gemini_event(writer, event)
                for event in translator.finish():
                    self.write_gemini_event(writer, event)
                writer.end()
            else:
                data = response.read()
                try:
                    obj = json.loads(data)
                except Exception as exc:
                    raise MediaError(f"Crucible returned invalid JSON: {exc}", 502, "upstream_error") from exc
                self.send_json(200, openai_response_to_gemini(obj, model))
            log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1), protocol="gemini", action=action, stream=streaming)
        except MediaError as error:
            if keepalive:
                keepalive.stop()
            self.send_gemini_error(error.status, error.message, writer)
        except Exception as exc:
            log("request_error", request_id=request_id, protocol="gemini", error=repr(exc))
            if keepalive:
                keepalive.stop()
            self.send_gemini_error(500, f"Gateway error: {exc}", writer)
        finally:
            if keepalive:
                keepalive.stop()
            if connection:
                connection.close()

    def do_omni_packet(self) -> None:
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > MAX_REQUEST_BYTES:
                raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
            if length > 0:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise MediaError("Request body ended before Content-Length.", 400, "incomplete_request")
            else:
                raw = self.rfile.read(MAX_REQUEST_BYTES + 1)
                if len(raw) > MAX_REQUEST_BYTES:
                    raise MediaError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
            try:
                payload = json.loads(raw)
            except Exception as exc:
                raise MediaError(f"Invalid JSON request: {exc}", 400, "invalid_json") from exc
            if not isinstance(payload, dict):
                raise MediaError("Packet request must be a JSON object.", 400, "invalid_json")
            if len(raw) > 10000:
                log("payload_shape", request_id=request_id, bytes=len(raw), parts=payload_part_summary(payload))
            self.send_json(200, omni_packet(payload, PIPELINE, request_id))
            log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1), media=True, stream=False)
        except MediaError as error:
            self.send_json(error.status, error.payload())
        except Exception as exc:
            log("request_error", request_id=request_id, error=repr(exc))
            self.send_json(500, {"error": {"message": f"Gateway error: {exc}", "type": "gateway_error"}})


def main() -> None:
    log("gateway_start", host=GATEWAY_HOST, port=GATEWAY_PORT, upstream=f"http://{UPSTREAM_HOST}:{UPSTREAM_PORT}/v1", whisper_model=WHISPER_MODEL, video_fps=VIDEO_FPS, video_max_frames=VIDEO_MAX_FRAMES, video_scene_threshold=VIDEO_SCENE_THRESHOLD, audio_words_max=AUDIO_WORDS_MAX)
    server = ThreadingHTTPServer((GATEWAY_HOST, GATEWAY_PORT), GatewayHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log("gateway_stop")


if __name__ == "__main__":
    main()
