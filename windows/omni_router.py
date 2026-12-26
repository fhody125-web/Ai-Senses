#!/usr/bin/env python3
"""Omni proxy router: small Omni model for media understanding, Nano for answers, gateway fallback."""
from __future__ import annotations

import base64
import copy
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import gateway

OMNI_HOST = os.getenv("OMNI_HOST", "127.0.0.1")
OMNI_PORT = int(os.getenv("OMNI_PORT", "8081"))
NANO_HOST = os.getenv("NANO_HOST", "192.168.8.40")
NANO_PORT = int(os.getenv("NANO_PORT", "8747"))
FALLBACK_HOST = os.getenv("FALLBACK_HOST", "192.168.8.40")
FALLBACK_PORT = int(os.getenv("FALLBACK_PORT", "8780"))
ROUTER_HOST = os.getenv("ROUTER_HOST", "0.0.0.0")
ROUTER_PORT = int(os.getenv("ROUTER_PORT", "8781"))
OMNI_MODEL = os.getenv("OMNI_MODEL", "LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M")
OMNI_TIMEOUT = float(os.getenv("OMNI_TIMEOUT", "90"))
ROUTER_CACHE_MAX = max(1, int(os.getenv("ROUTER_CACHE_MAX", "32")))
MEDIA_INSTRUCTION = "You are answering a media understanding request. Use the Omni media description as authoritative evidence. Do not use tools or inspect the media file again. Return a concise description of what is visible and audible."
MAX_REFERENCE_BYTES = max(1024, int(os.getenv("MAX_REFERENCE_BYTES", str(512 * 1024 * 1024))))
REFERENCE_DOWNLOAD_TIMEOUT = float(os.getenv("REFERENCE_DOWNLOAD_TIMEOUT", "120"))
MEDIA_EXTENSION_MIMES = {
    ".mp4": ("video", "video/mp4"), ".mkv": ("video", "video/x-matroska"), ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"), ".avi": ("video", "video/x-msvideo"),
    ".wav": ("audio", "audio/wav"), ".mp3": ("audio", "audio/mpeg"), ".ogg": ("audio", "audio/ogg"),
    ".flac": ("audio", "audio/flac"), ".m4a": ("audio", "audio/mp4"), ".aac": ("audio", "audio/aac"),
}
MEDIA_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+\.(?:mp4|mkv|mov|webm|avi|wav|mp3|ogg|flac|m4a|aac)(?:\?[^\s<>\"']*)?", re.IGNORECASE)
PATH_NOTE_PATTERN = re.compile(r"File (?:on|saved on) disk:\s*(?P<path>.+?)\s+\((?P<size>[^)]+)\)", re.IGNORECASE)
COMPRESS_MEDIA_MIN_BYTES = max(1024, int(os.getenv("COMPRESS_MEDIA_MIN_BYTES", str(32 * 1024 * 1024))))
COMPRESSION_VIDEO_WIDTH = max(160, int(os.getenv("COMPRESSION_VIDEO_WIDTH", "960")))
COMPRESSION_VIDEO_FPS = max(1, float(os.getenv("COMPRESSION_VIDEO_FPS", "30")))
COMPRESSION_TIMEOUT = float(os.getenv("COMPRESSION_TIMEOUT", "300"))
FFMPEG_PATH = os.getenv("FFMPEG_PATH", shutil.which("ffmpeg") or "ffmpeg")
COMPRESSION_CACHE_MAX = max(1, int(os.getenv("COMPRESSION_CACHE_MAX", "16")))
VIEW_MEDIA_DEFAULT_FRAMES = max(1, int(os.getenv("VIEW_MEDIA_DEFAULT_FRAMES", "8")))
COMPRESSION_CACHE: dict[str, gateway.MediaInput] = {}
COMPRESSION_LOCK = threading.Lock()


def log(event: str, **fields) -> None:
    gateway.log(event, **fields)


def http_open(host: str, port: int, method: str, path: str, body: bytes | None, headers: dict, timeout: float = 600):
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    connection.request(method, path, body=body, headers=headers)
    return connection, connection.getresponse()


def json_headers(accept: str = "application/json") -> dict:
    return {"Content-Type": "application/json", "Accept": accept}


def parse_omni_content(content: str) -> tuple[str, dict | None]:
    text = (content or "").strip()
    if not text:
        return "", None
    candidate = text
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()
    try:
        parsed = json.loads(candidate)
        return candidate, parsed if isinstance(parsed, dict) else None
    except Exception:
        return text, None


def description_text(result: dict) -> str:
    parsed = result.get("json")
    text = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) if isinstance(parsed, dict) else result.get("text", "")
    analysis = result.get("analysis")
    if analysis:
        text += "\n\n[Gateway analysis]\n" + analysis
    return text


def packet_text(packet: dict) -> str:
    return "\n".join(
        part["text"] for part in packet.get("parts", [])
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )


def omni_description_text(description: str) -> str:
    return f"[Omni media description] {description}\n[Instruction] Use this description and the gateway analysis as authoritative evidence. Use only timestamps and sound labels explicitly present in the supplied analysis; do not invent missing values. Include all scene colors, timestamps, sound labels, and measurements in your answer."


def compress_media(media: gateway.MediaInput) -> gateway.MediaInput:
    if media.kind not in ("audio", "video"):
        return media
    media_hash = hashlib.sha256(media.data).hexdigest()
    key = media_hash + media.kind + media.mime + str(COMPRESSION_VIDEO_WIDTH) + str(COMPRESSION_VIDEO_FPS)
    with COMPRESSION_LOCK:
        cached = COMPRESSION_CACHE.get(key)
        if cached is not None:
            return cached
    with tempfile.TemporaryDirectory(prefix="omni-compress-") as temp:
        workdir = Path(temp)
        input_path = workdir / ("input" + gateway.mime_extension(media.mime))
        input_path.write_bytes(media.data)
        if media.kind == "video":
            output = workdir / "compressed.mp4"
            output_mime = "video/mp4"
            command = [FFMPEG_PATH, "-nostdin", "-y", "-i", str(input_path), "-map", "0:v:0", "-map", "0:a?", "-vf", f"scale={COMPRESSION_VIDEO_WIDTH}:-2,fps={COMPRESSION_VIDEO_FPS:g}", "-c:v", "libx264", "-crf", "30", "-preset", "veryfast", "-c:a", "aac", "-b:a", "96k", str(output)]
        else:
            output = workdir / "compressed.ogg"
            output_mime = "audio/ogg"
            command = [FFMPEG_PATH, "-nostdin", "-y", "-i", str(input_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "64k", str(output)]
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=COMPRESSION_TIMEOUT, check=False)
        except subprocess.TimeoutExpired as exc:
            raise gateway.MediaError(f"Media compression timed out after {COMPRESSION_TIMEOUT:g}s.", 504, "compression_timeout") from exc
        if result.returncode != 0 or not output.exists() or output.stat().st_size == 0:
            detail = result.stderr.decode("utf-8", "replace")[-1500:].strip()
            raise gateway.MediaError(f"Media compression failed: {detail or 'ffmpeg error'}", 422, "compression_failed")
        raw = output.read_bytes()
        if len(raw) >= COMPRESS_MEDIA_MIN_BYTES:
            raise gateway.MediaError(f"Compressed media exceeds the {COMPRESS_MEDIA_MIN_BYTES}-byte limit.", 413, "media_too_large")
        compressed = gateway.MediaInput(media.kind, output_mime, raw, output.name)
    with COMPRESSION_LOCK:
        if len(COMPRESSION_CACHE) >= COMPRESSION_CACHE_MAX:
            COMPRESSION_CACHE.pop(next(iter(COMPRESSION_CACHE)))
        COMPRESSION_CACHE[key] = compressed
    log("media_compressed", media_hash=media_hash, kind=media.kind, original_bytes=len(media.data), compressed_bytes=len(raw), width=COMPRESSION_VIDEO_WIDTH, fps=COMPRESSION_VIDEO_FPS)
    return compressed


class OmniClient:
    def __init__(self):
        self.cache: dict[str, dict] = {}
        self.lock = threading.Lock()

    def gateway_packet(self, media: gateway.MediaInput) -> dict:
        if media.kind not in ("audio", "video", "image"):
            return {"parts": [], "text": ""}
        prompt_text = "Analyze the media."
        part = self.media_part(media)
        payload = {"messages": [{"role": "user", "content": [{"type": "text", "text": prompt_text}, part]}]}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection = None
        try:
            connection, response = http_open(FALLBACK_HOST, FALLBACK_PORT, "POST", "/v1/omni/packet", body, json_headers(), timeout=300)
            raw = response.read()
            if response.status != 200:
                raise RuntimeError(f"Gateway analysis returned HTTP {response.status}: {raw.decode('utf-8', 'replace')[-1000:]}")
            packet = json.loads(raw)
            parts = [item for item in packet.get("parts", []) if isinstance(item, dict) and not (item.get("type") == "text" and item.get("text") == prompt_text)]
            text = "\n".join(item["text"] for item in parts if isinstance(item.get("text"), str))
            if not parts or (media.kind in ("audio", "video") and not text):
                raise RuntimeError("Gateway analysis returned no media data.")
            log("gateway_analysis", media_hash=hashlib.sha256(media.data).hexdigest(), kind=media.kind, bytes=len(media.data), parts=len(parts))
            return {"parts": parts, "text": text}
        finally:
            if connection:
                connection.close()

    def gateway_analysis(self, media: gateway.MediaInput) -> str:
        return self.gateway_packet(media)["text"]

    def describe(self, media: gateway.MediaInput, prompt: str) -> dict:
        if media.kind == "video" or (media.kind == "audio" and len(media.data) >= COMPRESS_MEDIA_MIN_BYTES):
            media = compress_media(media)
        media_hash = hashlib.sha256(media.data).hexdigest()
        analysis = ""
        if media.kind in ("audio", "video"):
            try:
                analysis = self.gateway_analysis(media)
            except Exception as exc:
                log("gateway_analysis_unavailable", media_hash=media_hash, kind=media.kind, error=repr(exc))
        if analysis:
            prompt += "\n\nAuthoritative gateway analysis:\n" + analysis + "\nUse the exact timestamps and sound labels in this analysis; do not invent missing values."
        key = hashlib.sha256((media_hash + OMNI_MODEL + prompt + media.kind + media.mime).encode()).hexdigest()
        with self.lock:
            cached = self.cache.get(key)
            if cached is not None:
                log("omni_cache_hit", media_hash=media_hash, kind=media.kind)
                return cached
        part = self.media_part(media)
        payload = {
            "model": OMNI_MODEL,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, part]}],
            "stream": False,
            "temperature": 0,
            "max_tokens": 2048 if media.kind == "video" else 1024,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection = None
        try:
            connection, response = http_open(OMNI_HOST, OMNI_PORT, "POST", "/v1/chat/completions", body, json_headers(), timeout=OMNI_TIMEOUT)
            raw = response.read()
            if response.status != 200:
                raise RuntimeError(f"Omni server returned HTTP {response.status}: {raw.decode('utf-8', 'replace')[-1000:]}")
            obj = json.loads(raw)
            content = obj.get("choices", [{}])[0].get("message", {}).get("content", "")
            text, parsed = parse_omni_content(content)
            if not text:
                raise RuntimeError("Omni server returned an empty media description.")
            result = {"text": text, "json": parsed, "analysis": analysis, "timings": obj.get("timings"), "usage": obj.get("usage")}
            with self.lock:
                if len(self.cache) >= ROUTER_CACHE_MAX:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = result
            log("omni_described", media_hash=media_hash, kind=media.kind, bytes=len(media.data))
            return result
        finally:
            if connection:
                connection.close()

    @staticmethod
    def media_part(media: gateway.MediaInput) -> dict:
        encoded = base64.b64encode(media.data).decode("ascii")
        if media.kind == "audio":
            return {"type": "input_audio", "input_audio": {"data": encoded, "format": media.mime.split("/")[-1]}}
        if media.kind == "video":
            return {"type": "video_url", "video_url": {"url": f"data:{media.mime};base64,{encoded}"}}
        return {"type": "image_url", "image_url": {"url": f"data:{media.mime};base64,{encoded}"}}


def omni_prompt(kind: str) -> str:
    if kind == "audio":
        return "Return JSON with transcript, background_sounds, sound_events, and audio_description. Base every answer only on what can be heard."
    if kind == "video":
        return "Describe the video in detail. List the visible actions and UI steps in chronological order, scene changes, and audio. Return JSON with scene_changes as a list of timestamps in seconds and descriptions, plus audio_description and a detailed visual_description."
    return "Return JSON with visual_description and audio_description. Base every answer only on what can be seen."


def chat_user_text(payload: dict) -> str:
    texts = []
    for message in payload.get("messages", []):
        if not isinstance(message, dict) or message.get("role") != "user" or not isinstance(message.get("content"), list):
            continue
        for part in message["content"]:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
    return "\n".join(texts)


def gemini_user_text(payload: dict) -> str:
    texts = []
    for item in payload.get("contents", []):
        if not isinstance(item, dict) or item.get("role") != "user" or not isinstance(item.get("parts"), list):
            continue
        for part in item["parts"]:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts.append(part["text"])
    return "\n".join(texts)


def reference_kind_mime(uri: str) -> tuple[str, str] | None:
    path = urlsplit(uri).path if uri.startswith(("http://", "https://", "file://")) else uri
    return MEDIA_EXTENSION_MIMES.get(Path(path).suffix.lower())


def load_reference(uri: str) -> gateway.MediaInput | None:
    kind_mime = reference_kind_mime(uri)
    if kind_mime is None:
        return None
    kind, mime = kind_mime
    filename = Path(urlsplit(uri).path).name if uri.startswith(("http://", "https://", "file://")) else Path(uri).name
    try:
        if uri.startswith(("http://", "https://")):
            request = urllib.request.Request(uri, headers={"User-Agent": "omni-router"})
            with urllib.request.urlopen(request, timeout=REFERENCE_DOWNLOAD_TIMEOUT) as response:
                length = response.headers.get("Content-Length")
                if length and int(length) > MAX_REFERENCE_BYTES:
                    raise gateway.MediaError(f"Media exceeds the {MAX_REFERENCE_BYTES}-byte limit.", 413, "media_too_large")
                raw = response.read(MAX_REFERENCE_BYTES + 1)
                if len(raw) > MAX_REFERENCE_BYTES:
                    raise gateway.MediaError(f"Media exceeds the {MAX_REFERENCE_BYTES}-byte limit.", 413, "media_too_large")
                content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if content_type.startswith(("audio/", "video/", "image/")):
                    kind = content_type.split("/", 1)[0]
                    mime = content_type
        elif uri.startswith("file://"):
            path_text = unquote(urlsplit(uri).path)
            if re.match(r"^/[A-Za-z]:", path_text):
                path_text = path_text[1:]
            path = Path(path_text)
            if not path.is_file():
                raise gateway.MediaError(f"Media file not found: {uri}", 404, "media_not_found")
            if path.stat().st_size > MAX_REFERENCE_BYTES:
                raise gateway.MediaError(f"Media exceeds the {MAX_REFERENCE_BYTES}-byte limit.", 413, "media_too_large")
            raw = path.read_bytes()
        else:
            path = Path(uri)
            if not path.is_file():
                raise gateway.MediaError(f"Media file not found: {uri}", 404, "media_not_found")
            if path.stat().st_size > MAX_REFERENCE_BYTES:
                raise gateway.MediaError(f"Media exceeds the {MAX_REFERENCE_BYTES}-byte limit.", 413, "media_too_large")
            raw = path.read_bytes()
    except gateway.MediaError:
        raise
    except Exception as exc:
        raise gateway.MediaError(f"Could not read media reference {uri}: {exc}", 422, "invalid_media_reference") from exc
    return gateway.MediaInput(kind, mime, raw, filename)


def text_references(text: str) -> list[str]:
    references = []
    for match in PATH_NOTE_PATTERN.finditer(text):
        uri = match.group("path").strip()
        if reference_kind_mime(uri) is not None:
            references.append(uri)
    for match in MEDIA_URL_PATTERN.finditer(text):
        uri = match.group(0).rstrip(".,;)")
        if reference_kind_mime(uri) is not None:
            references.append(uri)
    unique = []
    seen = set()
    for uri in references:
        if uri not in seen:
            seen.add(uri)
            unique.append(uri)
    return unique


def gemini_media_from_part(part: dict) -> gateway.MediaInput | None:
    if not isinstance(part, dict):
        return None
    inline = part.get("inlineData") if isinstance(part.get("inlineData"), dict) else part.get("inline_data")
    if not isinstance(inline, dict):
        return None
    mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower()
    data = inline.get("data")
    if not isinstance(data, str):
        return None
    try:
        raw = base64.b64decode("".join(data.split()))
    except Exception:
        return None
    if mime.startswith("audio/"):
        kind = "audio"
    elif mime.startswith("video/"):
        kind = "video"
    elif mime.startswith("image/"):
        kind = "image"
    else:
        return None
    return gateway.MediaInput(kind, mime, raw)


def gemini_has_media(payload: dict) -> bool:
    def walk(value) -> bool:
        if isinstance(value, dict):
            if gemini_media_from_part(value) is not None:
                return True
            return any(walk(child) for child in value.values())
        if isinstance(value, list):
            return any(walk(child) for child in value)
        return False
    return walk(payload)


def replace_gemini_media(payload: dict) -> tuple[dict, list[gateway.MediaInput]]:
    media = []

    def walk(value):
        if isinstance(value, dict):
            current = gemini_media_from_part(value)
            if current is not None:
                media.append(current)
                return {"text": f"__OMNI_MEDIA_{len(media) - 1}__"}
            return {key: walk(child) for key, child in value.items()}
        if isinstance(value, list):
            return [walk(child) for child in value]
        return value

    return walk(payload), media


def extract_chat_media(payload: dict) -> list[gateway.MediaInput]:
    media = []
    for message in payload.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for part in message["content"]:
            if not isinstance(part, dict):
                continue
            try:
                current = gateway.media_from_part(part)
            except Exception:
                current = None
            if current is not None:
                media.append(current)
    return media


def replace_chat_media(payload: dict, descriptions: list[str]) -> dict:
    result = copy.deepcopy(payload)
    index = 0
    for message in result.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        content = []
        for part in message["content"]:
            if not isinstance(part, dict):
                content.append(part)
                continue
            try:
                media = gateway.media_from_part(part)
            except Exception:
                media = None
            if media is None:
                content.append(part)
            else:
                description = descriptions[index] if index < len(descriptions) else ""
                content.append({"type": "text", "text": omni_description_text(description)})
                index += 1
        message["content"] = content
    return result


def replace_placeholders(value, descriptions: list[str]):
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if key == "text" and isinstance(child, str):
                for index, description in enumerate(descriptions):
                    child = child.replace(f"__OMNI_MEDIA_{index}__", omni_description_text(description))
                result[key] = child
            else:
                result[key] = replace_placeholders(child, descriptions)
        return result
    if isinstance(value, list):
        return [replace_placeholders(child, descriptions) for child in value]
    return value


def prepare_chat_references(payload: dict) -> tuple[dict, list[gateway.MediaInput]]:
    result = copy.deepcopy(payload)
    media = []
    for message in result.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        content = []
        for part in message["content"]:
            if not isinstance(part, dict):
                content.append(part)
                continue
            try:
                current = gateway.media_from_part(part)
            except Exception:
                current = None
            if current is not None:
                media.append(current)
                content.append({"type": "text", "text": f"__OMNI_MEDIA_{len(media) - 1}__"})
                continue
            content.append(part)
            if part.get("type") == "text" and isinstance(part.get("text"), str) and "__OMNI_MEDIA_" not in part["text"]:
                for uri in text_references(part["text"]):
                    current = load_reference(uri)
                    if current is not None:
                        media.append(current)
                        content.append({"type": "text", "text": f"__OMNI_MEDIA_{len(media) - 1}__"})
        message["content"] = content
    return result, media


def prepare_gemini_references(payload: dict) -> tuple[dict, list[gateway.MediaInput]]:
    replaced, media = replace_gemini_media(payload)
    contents = replaced.get("contents")
    if not isinstance(contents, list):
        return replaced, media

    def walk_contents(items):
        result = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("parts"), list):
                result.append(item)
                continue
            new_item = dict(item)
            parts = []
            for part in item["parts"]:
                if isinstance(part, dict) and isinstance(part.get("text"), str) and "__OMNI_MEDIA_" not in part["text"]:
                    parts.append(part)
                    for uri in text_references(part["text"]):
                        current = load_reference(uri)
                        if current is not None:
                            media.append(current)
                            parts.append({"text": f"__OMNI_MEDIA_{len(media) - 1}__"})
                else:
                    parts.append(part)
            new_item["parts"] = parts
            result.append(new_item)
        return result

    replaced["contents"] = walk_contents(contents)
    return replaced, media


def with_media_instruction(payload: dict) -> dict:
    result = copy.deepcopy(payload)
    messages = result.get("messages")
    if isinstance(messages, list):
        if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
            content = messages[0].get("content")
            if isinstance(content, str):
                messages[0]["content"] = content + "\n" + MEDIA_INSTRUCTION
            elif isinstance(content, list):
                content.append({"type": "text", "text": MEDIA_INSTRUCTION})
            else:
                messages[0]["content"] = MEDIA_INSTRUCTION
        else:
            messages.insert(0, {"role": "system", "content": MEDIA_INSTRUCTION})
    return result


def media_description_request(payload: dict) -> bool:
    if "messages" in payload:
        text = chat_user_text(payload)
    else:
        text = gemini_user_text(payload)
    text = text.lower()
    return any(keyword in text for keyword in ["describe", "transcribe", "what do you see and hear", "what happens", "summarize", "caption"])


def strip_media_tools(payload: dict) -> dict:
    result = copy.deepcopy(payload)
    result.pop("tools", None)
    result.pop("tool_choice", None)
    return result


DIRECT_MEDIA_NOTE = "[Earlier media attachment omitted from this text-only follow-up.]"
VIEW_MEDIA_TOOL = {
    "type": "function",
    "function": {
        "name": "view_media",
        "description": "Inspect previously attached video frames or images visually yourself. Use this for specific static visual questions about earlier media, such as text, objects, colors, UI, layout, or details visible in frames. Pass `time` in seconds when the user refers to a specific moment; omit `time` to inspect a small evenly sampled set of frames across the whole media. For motion, timing, or sound/audio, use omni_media instead.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Specific visual detail to look for in the previously attached media."},
                "time": {"type": "number", "description": "Optional timestamp in seconds of the video frame to inspect, for example 14.5. Omit to inspect sampled frames across the whole video."},
            },
            "required": ["question"],
        },
    },
}
OMNI_MEDIA_TOOL = {
    "type": "function",
    "function": {
        "name": "omni_media",
        "description": "Analyze motion, temporal changes, or sound/audio from previously attached media using the local Omni media model. Use only for follow-up questions involving motion, timing, scene changes, or sound/audio that cannot be answered from static frames.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Specific motion, timing, or sound/audio detail to inspect in the previously attached media."},
            },
            "required": ["question"],
        },
    },
}
OMNI_MEDIA_TOOL_INSTRUCTION = "You have earlier media in this conversation. For specific static visual questions, call view_media to inspect the frames yourself. Call omni_media only when the question involves motion, timing, changes over time, or sound/audio. Do not call either tool for unrelated questions."


def tool_arguments(arguments) -> dict:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            arguments = {"question": arguments}
    return arguments if isinstance(arguments, dict) else {}


def parse_media_time(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip().lower().rstrip("s")
    try:
        return max(0.0, float(text))
    except Exception:
        pass
    try:
        total = 0.0
        for part in text.split(":"):
            total = total * 60 + float(part)
        return max(0.0, total)
    except Exception:
        return None


def select_visual_parts(packet: dict, requested_times: list[float]) -> list[dict]:
    parts = packet.get("parts") or []
    header = []
    frames = []
    current_label = None
    label_pattern = re.compile(r"^\[Video frame,\s*([0-9:.]+)\]\s*(.*)$")
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "image_url":
            if current_label is not None:
                frames.append({"timestamp": current_label[0], "label": current_label[1], "image": copy.deepcopy(part)})
            else:
                header.append(copy.deepcopy(part))
        elif isinstance(part.get("text"), str):
            match = label_pattern.match(part["text"])
            if match:
                timestamp = parse_media_time(match.group(1))
                current_label = (timestamp if timestamp is not None else 0.0, copy.deepcopy(part))
            else:
                header.append(copy.deepcopy(part))
        else:
            header.append(copy.deepcopy(part))
    if not frames:
        return copy.deepcopy(parts)
    result = copy.deepcopy(header)
    if requested_times:
        seen = set()
        for requested in requested_times:
            best = min(frames, key=lambda item: abs(item["timestamp"] - requested))
            key = round(best["timestamp"], 3)
            if key in seen:
                continue
            seen.add(key)
            result.append({"type": "text", "text": f"[Requested {requested:g}s; nearest sampled frame at {best['timestamp']:g}s]"})
            result.append(best["label"])
            result.append(best["image"])
        return result
    limit = min(len(frames), VIEW_MEDIA_DEFAULT_FRAMES)
    if limit >= len(frames):
        chosen = frames
    elif limit == 1:
        chosen = [frames[0]]
    else:
        indices = [round(index * (len(frames) - 1) / (limit - 1)) for index in range(limit)]
        chosen = [frames[index] for index in sorted(set(indices))]
    for frame in chosen:
        result.append({"type": "text", "text": f"[Selected sampled frame at {frame['timestamp']:g}s]"})
        result.append(frame["label"])
        result.append(frame["image"])
    return result


def with_system_text(payload: dict, text: str) -> dict:
    result = copy.deepcopy(payload)
    messages = result.get("messages")
    if not isinstance(messages, list):
        messages = []
        result["messages"] = messages
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
        content = messages[0].get("content")
        if isinstance(content, str):
            messages[0]["content"] = content + "\n" + text
        elif isinstance(content, list):
            content.append({"type": "text", "text": text})
        else:
            messages[0]["content"] = text
    else:
        messages.insert(0, {"role": "system", "content": text})
    return result


def add_media_tools(payload: dict) -> dict:
    result = with_system_text(payload, OMNI_MEDIA_TOOL_INSTRUCTION)
    added = [copy.deepcopy(VIEW_MEDIA_TOOL), copy.deepcopy(OMNI_MEDIA_TOOL)]
    tools = result.get("tools")
    result["tools"] = (list(tools) + added) if isinstance(tools, list) else added
    return result


def gemini_part_is_media(part: dict) -> bool:
    if not isinstance(part, dict):
        return False
    inline = part.get("inlineData") if isinstance(part.get("inlineData"), dict) else part.get("inline_data")
    if not isinstance(inline, dict):
        return False
    mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower()
    return isinstance(inline.get("data"), str) and mime.startswith(("audio/", "video/", "image/"))


def gemini_turn_has_media(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    for part in item.get("parts", []) if isinstance(item.get("parts"), list) else []:
        if not isinstance(part, dict):
            continue
        if gemini_part_is_media(part):
            return True
        if isinstance(part.get("text"), str) and text_references(part["text"]):
            return True
    return False


def gemini_turn_text(item: dict) -> str:
    if not isinstance(item, dict):
        return ""
    return "\n".join(part["text"] for part in item.get("parts", []) if isinstance(part, dict) and isinstance(part.get("text"), str))


def gemini_latest_user(payload: dict):
    contents = payload.get("contents")
    if not isinstance(contents, list):
        return None, None
    for index in range(len(contents) - 1, -1, -1):
        item = contents[index]
        if isinstance(item, dict) and (item.get("role") or "user") == "user" and isinstance(item.get("parts"), list):
            return index, item
    return None, None


def gemini_latest_turn_has_media(payload: dict) -> bool:
    _, latest = gemini_latest_user(payload)
    return latest is not None and gemini_turn_has_media(latest)


def gemini_history_has_media(payload: dict) -> bool:
    contents = payload.get("contents")
    if not isinstance(contents, list):
        return False
    latest_index, _ = gemini_latest_user(payload)
    return any(gemini_turn_has_media(item) for index, item in enumerate(contents) if index != latest_index and isinstance(item, dict))


def strip_gemini_media_for_direct(payload: dict) -> dict:
    def walk(value):
        if isinstance(value, dict):
            if gemini_part_is_media(value):
                return {"text": DIRECT_MEDIA_NOTE}
            return {key: walk(child) for key, child in value.items()}
        if isinstance(value, list):
            return [walk(child) for child in value]
        return value
    return walk(payload)


def chat_part_is_media(part: dict) -> bool:
    try:
        return gateway.media_from_part(part) is not None
    except Exception:
        return False


def chat_turn_has_media(message: dict) -> bool:
    if not isinstance(message, dict) or not isinstance(message.get("content"), list):
        return False
    for part in message["content"]:
        if not isinstance(part, dict):
            continue
        if chat_part_is_media(part):
            return True
        if part.get("type") == "text" and isinstance(part.get("text"), str) and text_references(part["text"]):
            return True
    return False


def chat_message_text(message: dict) -> str:
    if not isinstance(message, dict) or not isinstance(message.get("content"), list):
        return ""
    return "\n".join(part["text"] for part in message["content"] if isinstance(part, dict) and isinstance(part.get("text"), str))


def chat_latest_user(payload: dict):
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return None, None
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, dict) and message.get("role") == "user":
            return index, message
    return None, None


def chat_latest_turn_has_media(payload: dict) -> bool:
    _, latest = chat_latest_user(payload)
    return latest is not None and chat_turn_has_media(latest)


def chat_history_has_media(payload: dict) -> bool:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return False
    latest_index, _ = chat_latest_user(payload)
    return any(chat_turn_has_media(message) for index, message in enumerate(messages) if index != latest_index and isinstance(message, dict))


def strip_chat_media_for_direct(payload: dict) -> dict:
    result = copy.deepcopy(payload)
    for message in result.get("messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        content = []
        for part in message["content"]:
            if isinstance(part, dict) and chat_part_is_media(part):
                content.append({"type": "text", "text": DIRECT_MEDIA_NOTE})
            else:
                content.append(part)
        message["content"] = content
    return result


class OmniRouterHandler(gateway.GatewayHandler):
    def read_json(self) -> tuple[bytes, dict]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > gateway.MAX_REQUEST_BYTES:
            raise gateway.MediaError(f"Request exceeds the {gateway.MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
        if length > 0:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise gateway.MediaError("Request body ended before Content-Length.", 400, "incomplete_request")
        else:
            raw = self.rfile.read(gateway.MAX_REQUEST_BYTES + 1)
            if len(raw) > gateway.MAX_REQUEST_BYTES:
                raise gateway.MediaError(f"Request exceeds the {gateway.MAX_REQUEST_BYTES}-byte limit.", 413, "request_too_large")
        try:
            payload = json.loads(raw)
        except Exception as exc:
            raise gateway.MediaError(f"Invalid JSON request: {exc}", 400, "invalid_json") from exc
        if not isinstance(payload, dict):
            raise gateway.MediaError("Request must be a JSON object.", 400, "invalid_json")
        return raw, payload

    def send_raw(self, status: int, content_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def proxy_response(self, connection, response, stream: bool) -> None:
        content_type = (response.getheader("Content-Type") or "").lower()
        if stream and content_type.startswith("text/event-stream"):
            writer, keepalive = self.start_sse()
            keepalive.stop()
            try:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    writer.write(chunk)
            finally:
                keepalive.stop()
                writer.end()
            return
        data = response.read()
        self.send_raw(response.status, response.getheader("Content-Type") or "application/json", data)

    def proxy_to(self, host: str, port: int, path: str, body: bytes, stream: bool) -> None:
        connection = None
        try:
            connection, response = http_open(host, port, "POST", path, body, json_headers("text/event-stream" if stream else "application/json"))
            self.proxy_response(connection, response, stream)
        except (OSError, http.client.HTTPException) as exc:
            self.send_json(502, {"error": {"message": f"Upstream error: {exc}", "type": "upstream_error"}})
        finally:
            if connection:
                connection.close()

    def call_nano_json(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        connection = None
        try:
            connection, response = http_open(NANO_HOST, NANO_PORT, "POST", "/v1/chat/completions", body, json_headers(), timeout=600)
            raw = response.read()
            if response.status != 200:
                raise RuntimeError(f"Nano upstream error HTTP {response.status}: {raw.decode('utf-8', 'replace')[-1000:]}")
            return json.loads(raw)
        finally:
            if connection:
                connection.close()

    def run_omni_media_tool(self, original_payload: dict, protocol: str, arguments, request_id: str) -> str:
        arguments = tool_arguments(arguments)
        question = str(arguments.get("question") or "").strip() or "Describe the details relevant to the current follow-up question."
        started = time.monotonic()
        try:
            if protocol == "gemini":
                _, media = prepare_gemini_references(original_payload)
            else:
                _, media = prepare_chat_references(original_payload)
            if not media:
                return "No previously attached media was found to analyze."
            log("router_media_tool_start", request_id=request_id, protocol=protocol, media=len(media), question=question[:200])
            results = []
            for item in media:
                prompt = omni_prompt(item.kind) + "\nFocus: " + question
                result = OMNI.describe(item, prompt)
                results.append(description_text(result))
            log("router_media_tool_done", request_id=request_id, protocol=protocol, media=len(media), duration_ms=round((time.monotonic() - started) * 1000, 1))
            return "\n\n".join(results)
        except Exception as exc:
            log("router_media_tool_error", request_id=request_id, protocol=protocol, error=repr(exc))
            return f"Omni media analysis failed: {exc}"

    def complete_with_visual_media(self, original_payload: dict, protocol: str, request_id: str, openai_payload: dict, view_calls: list, omni_calls: list) -> dict:
        started = time.monotonic()
        media = []
        packets = []
        try:
            if protocol == "gemini":
                _, media = prepare_gemini_references(original_payload)
            else:
                _, media = prepare_chat_references(original_payload)
            for item in media:
                packets.append(OMNI.gateway_packet(item))
        except Exception as exc:
            log("router_media_view_error", request_id=request_id, protocol=protocol, error=repr(exc))
        questions = []
        requested_times = []
        for call in view_calls:
            args = tool_arguments((call.get("function") or {}).get("arguments"))
            question = str(args.get("question") or "").strip()
            requested_time = parse_media_time(args.get("time"))
            if question:
                questions.append(question)
            if requested_time is not None:
                requested_times.append(requested_time)
        omni_results = []
        for call in omni_calls:
            omni_results.append(self.run_omni_media_tool(original_payload, protocol, (call.get("function") or {}).get("arguments"), request_id))
        content = [{"type": "text", "text": "Earlier media inspection requested by the model." + (" Questions: " + " | ".join(questions) if questions else "")}]
        frame_count = 0
        for packet in packets:
            for part in select_visual_parts(packet, requested_times):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    frame_count += 1
                content.append(copy.deepcopy(part))
        if omni_results:
            content.append({"type": "text", "text": "Omni motion/audio analysis:\n" + "\n\n".join(omni_results)})
        if not packets and not omni_results:
            content.append({"type": "text", "text": "No earlier media data was available to inspect."})
        content.append({"type": "text", "text": "Use the supplied media frames and analysis to answer the user's latest question directly. Do not call or mention tools."})
        messages = copy.deepcopy(openai_payload.get("messages") or [])
        messages.append({"role": "user", "content": content})
        next_payload = copy.deepcopy(openai_payload)
        next_payload["messages"] = messages
        next_payload.pop("tools", None)
        next_payload.pop("tool_choice", None)
        next_payload["stream"] = False
        next_payload.pop("stream_options", None)
        log("router_media_view_followup", request_id=request_id, protocol=protocol, media=len(media), view_calls=len(view_calls), omni_calls=len(omni_calls), times=requested_times, frames=frame_count, duration_ms=round((time.monotonic() - started) * 1000, 1))
        return self.call_nano_json(next_payload)

    def complete_with_media_tool(self, original_payload: dict, model: str, protocol: str, request_id: str) -> dict:
        if protocol == "gemini":
            direct_payload = strip_gemini_media_for_direct(original_payload)
            openai_payload = gateway.gemini_request_to_openai(direct_payload, model, None, request_id, stream=False)
        else:
            direct_payload = strip_chat_media_for_direct(original_payload)
            openai_payload = copy.deepcopy(direct_payload)
            openai_payload["stream"] = False
            openai_payload.pop("stream_options", None)
            if model:
                openai_payload["model"] = model
        openai_payload = add_media_tools(openai_payload)
        response_json = self.call_nano_json(openai_payload)
        message = (response_json.get("choices") or [{}])[0].get("message") or {}
        tool_calls = message.get("tool_calls") or []
        synthetic = [call for call in tool_calls if isinstance(call, dict) and (call.get("function") or {}).get("name") in ("view_media", "omni_media")]
        if not synthetic:
            return response_json
        view_calls = [call for call in synthetic if (call.get("function") or {}).get("name") == "view_media"]
        omni_calls = [call for call in synthetic if (call.get("function") or {}).get("name") == "omni_media"]
        log("router_media_tool_request", request_id=request_id, protocol=protocol, view_calls=len(view_calls), omni_calls=len(omni_calls))
        if view_calls:
            return self.complete_with_visual_media(original_payload, protocol, request_id, openai_payload, view_calls, omni_calls)
        messages = list(openai_payload.get("messages") or [])
        assistant_calls = []
        for call in omni_calls:
            call_copy = copy.deepcopy(call)
            if not call_copy.get("id"):
                call_copy["id"] = f"call_{uuid.uuid4().hex[:24]}"
            call_copy.setdefault("type", "function")
            assistant_calls.append(call_copy)
        messages.append({"role": "assistant", "content": message.get("content") or None, "tool_calls": assistant_calls})
        for call in assistant_calls:
            function = call.get("function") or {}
            result = self.run_omni_media_tool(original_payload, protocol, function.get("arguments"), request_id)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        next_payload = copy.deepcopy(openai_payload)
        next_payload["messages"] = messages
        next_payload.pop("tools", None)
        next_payload.pop("tool_choice", None)
        next_payload["stream"] = False
        next_payload.pop("stream_options", None)
        log("router_media_tool_followup", request_id=request_id, protocol=protocol)
        return self.call_nano_json(next_payload)

    def send_gemini_openai_response(self, model: str, openai_obj: dict, streaming: bool) -> None:
        gemini = gateway.openai_response_to_gemini(openai_obj, model)
        if not streaming:
            self.send_json(200, gemini)
            return
        writer, keepalive = self.start_sse()
        keepalive.stop()
        try:
            candidates = gemini.get("candidates") or []
            parts = []
            finish = "STOP"
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                parts.extend((candidate.get("content") or {}).get("parts") or [])
                finish = candidate.get("finishReason") or finish
            if parts:
                event = {"candidates": [{"content": {"role": "model", "parts": parts}, "index": 0}]}
                writer.write(("data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
            final = {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": finish, "index": 0}], "modelVersion": model}
            if gemini.get("usageMetadata"):
                final["usageMetadata"] = gemini["usageMetadata"]
            writer.write(("data: " + json.dumps(final, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
        finally:
            keepalive.stop()
            writer.end()

    def send_chat_openai_response(self, openai_obj: dict, streaming: bool) -> None:
        if not streaming:
            self.send_json(200, openai_obj)
            return
        writer, keepalive = self.start_sse()
        keepalive.stop()
        try:
            choice = (openai_obj.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            delta = {}
            if message.get("role"):
                delta["role"] = message["role"]
            if message.get("reasoning_content"):
                delta["reasoning_content"] = message["reasoning_content"]
            if message.get("content"):
                delta["content"] = message["content"]
            if message.get("tool_calls"):
                converted = []
                for index, call in enumerate(message["tool_calls"]):
                    if isinstance(call, dict):
                        item = copy.deepcopy(call)
                        item["index"] = index
                        converted.append(item)
                if converted:
                    delta["tool_calls"] = converted
            base_id = openai_obj.get("id") or f"chatcmpl-{uuid.uuid4().hex}"
            created = openai_obj.get("created") or int(time.time())
            if delta:
                event = {"id": base_id, "object": "chat.completion.chunk", "created": created, "model": openai_obj.get("model", ""), "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                writer.write(("data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
            final = {"id": base_id, "object": "chat.completion.chunk", "created": created, "model": openai_obj.get("model", ""), "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason") or "stop"}]}
            if openai_obj.get("usage"):
                final["usage"] = openai_obj["usage"]
            writer.write(("data: " + json.dumps(final, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
            writer.write(b"data: [DONE]\n\n")
        finally:
            keepalive.stop()
            writer.end()

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self.send_json(200, {"status": "ok", "service": "omni-router", "omni_model": OMNI_MODEL, "omni": f"http://{OMNI_HOST}:{OMNI_PORT}", "nano": f"http://{NANO_HOST}:{NANO_PORT}", "fallback": f"http://{FALLBACK_HOST}:{FALLBACK_PORT}", "cache_entries": len(OMNI.cache)})
            return
        self.send_json(404, {"error": {"message": "Not found", "type": "not_found"}})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        gemini_match = re.match(r"^/(?:v1beta/)?models/(.+):(streamGenerateContent|generateContent)$", path)
        if gemini_match:
            self.do_gemini(unquote(gemini_match.group(1)), gemini_match.group(2))
            return
        if path == "/v1/chat/completions":
            self.do_chat()
            return
        self.send_json(404, {"error": {"message": "Not found", "type": "not_found"}})

    def do_chat(self) -> None:
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        try:
            raw, payload = self.read_json()
        except gateway.MediaError as error:
            self.send_json(error.status, error.payload())
            return
        stream = bool(payload.get("stream"))
        try:
            if chat_latest_turn_has_media(payload):
                prepared, media = prepare_chat_references(payload)
                if not media:
                    log("router_direct", request_id=request_id, stream=stream, protocol="openai", history_media_omitted=False)
                    self.proxy_to(NANO_HOST, NANO_PORT, "/v1/chat/completions", raw, stream)
                    return
                descriptions = [OMNI.describe(media_item, omni_prompt(media_item.kind)) for media_item in media]
                texts = [description_text(item) for item in descriptions]
                modified = strip_media_tools(with_media_instruction(replace_placeholders(prepared, texts)))
                body = json.dumps(modified, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                log("router_omni_chat", request_id=request_id, media=len(media), stream=stream)
                self.proxy_to(NANO_HOST, NANO_PORT, "/v1/chat/completions", body, stream)
                return
            if chat_history_has_media(payload):
                log("router_direct", request_id=request_id, stream=stream, protocol="openai", history_media_omitted=True, media_tool=True)
                response_json = self.complete_with_media_tool(payload, payload.get("model", ""), "openai", request_id)
                self.send_chat_openai_response(response_json, stream)
                return
            log("router_direct", request_id=request_id, stream=stream, protocol="openai", history_media_omitted=False)
            self.proxy_to(NANO_HOST, NANO_PORT, "/v1/chat/completions", raw, stream)
        except Exception as exc:
            log("router_fallback_chat", request_id=request_id, error=repr(exc))
            self.proxy_to(FALLBACK_HOST, FALLBACK_PORT, "/v1/chat/completions", raw, stream)
        finally:
            log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1), protocol="openai", stream=stream)

    def do_gemini(self, model: str, action: str) -> None:
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        streaming = action == "streamGenerateContent"
        try:
            raw, payload = self.read_json()
        except gateway.MediaError as error:
            self.send_json(error.status, error.payload())
            return
        try:
            if gemini_latest_turn_has_media(payload):
                replaced, media = prepare_gemini_references(payload)
                if not media:
                    openai_payload = gateway.gemini_request_to_openai(replaced, model, None, request_id, stream=streaming)
                    body = json.dumps(openai_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    log("router_direct", request_id=request_id, stream=streaming, protocol="gemini", history_media_omitted=False)
                    self.proxy_gemini_nano(model, body, streaming)
                    return
                descriptions = [OMNI.describe(media_item, omni_prompt(media_item.kind)) for media_item in media]
                texts = [description_text(item) for item in descriptions]
                openai_payload = gateway.gemini_request_to_openai(replaced, model, None, request_id, stream=streaming)
                openai_payload = strip_media_tools(with_media_instruction(replace_placeholders(openai_payload, texts)))
                body = json.dumps(openai_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                log("router_omni_gemini", request_id=request_id, media=len(media), stream=streaming)
                self.proxy_gemini_nano(model, body, streaming)
                return
            if gemini_history_has_media(payload):
                log("router_direct", request_id=request_id, stream=streaming, protocol="gemini", history_media_omitted=True, media_tool=True)
                response_json = self.complete_with_media_tool(payload, model, "gemini", request_id)
                self.send_gemini_openai_response(model, response_json, streaming)
                return
            openai_payload = gateway.gemini_request_to_openai(payload, model, None, request_id, stream=streaming)
            body = json.dumps(openai_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            log("router_direct", request_id=request_id, stream=streaming, protocol="gemini", history_media_omitted=False)
            self.proxy_gemini_nano(model, body, streaming)
        except Exception as exc:
            log("router_fallback_gemini", request_id=request_id, error=repr(exc))
            self.proxy_fallback_gemini(model, action, raw, streaming)
        finally:
            log("request_done", request_id=request_id, duration_ms=round((time.monotonic() - started) * 1000, 1), protocol="gemini", action=action, stream=streaming)

    def proxy_gemini_nano(self, model: str, body: bytes, streaming: bool) -> None:
        connection = None
        try:
            connection, response = http_open(NANO_HOST, NANO_PORT, "POST", "/v1/chat/completions", body, json_headers("text/event-stream" if streaming else "application/json"))
            if not streaming:
                data = response.read()
                if response.status != 200:
                    self.send_raw(response.status, response.getheader("Content-Type") or "application/json", data)
                    return
                self.send_json(200, gateway.openai_response_to_gemini(json.loads(data), model))
                return
            content_type = (response.getheader("Content-Type") or "").lower()
            if response.status != 200 or not content_type.startswith("text/event-stream"):
                data = response.read()
                self.send_raw(response.status, response.getheader("Content-Type") or "application/json", data)
                return
            translator = gateway.GeminiStreamTranslator(model)
            writer, keepalive = self.start_sse()
            keepalive.stop()
            try:
                while True:
                    line = response.readline()
                    if not line:
                        break
                    obj = gateway.openai_sse_data(line)
                    if obj == "[DONE]":
                        break
                    if isinstance(obj, dict):
                        for event in translator.feed(obj):
                            writer.write(("data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
                for event in translator.finish():
                    writer.write(("data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
            finally:
                keepalive.stop()
                writer.end()
        except (OSError, http.client.HTTPException, ValueError) as exc:
            self.send_json(502, {"error": {"message": f"Nano upstream error: {exc}", "type": "upstream_error"}})
        finally:
            if connection:
                connection.close()

    def proxy_fallback_gemini(self, model: str, action: str, raw: bytes, streaming: bool) -> None:
        path = f"/v1beta/models/{quote(model, safe='')}:{action}"
        if streaming:
            path += "?alt=sse"
        self.proxy_to(FALLBACK_HOST, FALLBACK_PORT, path, raw, streaming)


OMNI = OmniClient()


def main() -> None:
    log("omni_router_start", host=ROUTER_HOST, port=ROUTER_PORT, omni_model=OMNI_MODEL, omni=f"http://{OMNI_HOST}:{OMNI_PORT}", nano=f"http://{NANO_HOST}:{NANO_PORT}", fallback=f"http://{FALLBACK_HOST}:{FALLBACK_PORT}")
    server = gateway.ThreadingHTTPServer((ROUTER_HOST, ROUTER_PORT), OmniRouterHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log("omni_router_stop")


if __name__ == "__main__":
    main()
