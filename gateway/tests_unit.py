import base64
import copy
import json
import gateway


def check(condition, message):
    if not condition:
        raise AssertionError(message)


wav = base64.b64encode(b"wav-test").decode()
mp4 = base64.b64encode(b"mp4-test").decode()
audio_part = {"type": "input_audio", "input_audio": {"data": wav, "format": "wav"}}
video_part = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + mp4}}
audio = gateway.media_from_part(audio_part)
video = gateway.media_from_part(video_part)
check(audio.kind == "audio" and audio.data == b"wav-test", "input_audio shape")
check(video.kind == "video" and video.data == b"mp4-test", "video_url shape")
file_part = {"type": "file", "file": {"file_data": "data:audio/wav;base64," + wav}}
check(gateway.media_from_part(file_part).kind == "audio", "file data URL shape")
audio_url_part = {"type": "audio_url", "audio_url": {"url": "data:audio/wav;base64," + wav}}
check(gateway.media_from_part(audio_url_part).kind == "audio", "audio_url shape")
input_file_part = {"type": "input_file", "input_file": {"file_url": "data:video/mp4;base64," + mp4}}
check(gateway.media_from_part(input_file_part).kind == "video", "input_file shape")
input_video_part = {"type": "input_video", "video_url": "data:video/mp4;base64," + mp4}
check(gateway.media_from_part(input_video_part).kind == "video", "input_video shape")
check(gateway.has_media_shape({"messages": [{"content": [input_video_part]}]}), "input_video media detection")
image_part = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}
check(gateway.media_from_part(image_part) is None, "image must pass through")
binary_mp4 = base64.b64encode(b"\x00\x00\x00\x18ftypisom").decode()
binary_video_part = {"type": "image_url", "image_url": {"url": "data:application/octet-stream;base64," + binary_mp4}, "filename": "clip.mp4"}
binary_video = gateway.media_from_part(binary_video_part)
check(binary_video is not None and binary_video.kind == "video", "generic binary video detection")
check(gateway.has_media_shape({"messages": [{"content": [binary_video_part]}]}), "generic binary media shape detection")
binary_file_part = {"type": "file", "file": {"file_data": "data:application/octet-stream;base64," + binary_mp4}}
check(gateway.media_from_part(binary_file_part).kind == "video", "generic binary file detection")
generic_binary_image = {"type": "image_url", "image_url": {"url": "data:application/octet-stream;base64,AA=="}}
check(gateway.media_from_part(generic_binary_image) is None, "unknown generic binary must pass through")
check(not gateway.has_media_shape({"messages": [{"content": [generic_binary_image]}]}), "unknown binary fast path")
payload = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": "x"}, audio_part]}], "temperature": 0, "tools": []}
original = copy.deepcopy(payload)

class FakePipeline:
    def process(self, media, request_id):
        return {"kind": "audio", "transcript": [{"start": 0, "end": 1, "text": "hello"}], "sounds": []}

rewritten, changed = gateway.rewrite_media(payload, FakePipeline(), "test")
check(changed, "media rewrite should change request")
check(rewritten["model"] == original["model"] and rewritten["temperature"] == 0 and rewritten["tools"] == [], "fields preserved")
texts = [p["text"] for p in rewritten["messages"][0]["content"] if p["type"] == "text"]
check(any("[Audio transcript, 00:00] hello" in text for text in texts), "transcript text block")
check(any("no native audio understanding" in text for text in texts), "native audio disclaimer")
check(gateway.has_media_shape(original), "media shape detection")
check(not gateway.has_media_shape({"messages": [{"content": [image_part]}]}), "image-only fast path")
import tempfile
from pathlib import Path
with tempfile.TemporaryDirectory() as temp:
    old_cache, old_limit = gateway.CACHE_DIR, gateway.CACHE_MAX_ENTRIES
    gateway.CACHE_DIR, gateway.CACHE_MAX_ENTRIES = Path(temp), 1
    older = Path(temp) / "older"
    newer = Path(temp) / "newer"
    older.mkdir(); newer.mkdir()
    (older / "meta.json").write_text('{"last_used": 1}')
    (newer / "meta.json").write_text('{"last_used": 9999999999}')
    gateway.MediaPipeline()
    check(not older.exists() and newer.exists(), "LRU cleanup keeps newest entry")
    gateway.CACHE_DIR, gateway.CACHE_MAX_ENTRIES = old_cache, old_limit
packet = gateway.omni_packet(payload, FakePipeline(), "test")
check(packet["object"] == "omni.media_packet", "Omni packet shape")
check(any("[Audio transcript, 00:00] hello" in part.get("text", "") for part in packet["parts"]), "Omni packet transcript")
response_payload = {"input": [{"type": "message", "role": "user", "content": [audio_part]}]}
response_packet = gateway.omni_packet(response_payload, FakePipeline(), "test")
check(any("[Audio transcript, 00:00] hello" in part.get("text", "") for part in response_packet["parts"]), "Omni packet Responses input")
# Gemini generate-content protocol translation
gemini_audio_inline = {"mimeType": "audio/wav", "data": base64.b64encode(b"RIFF\x00\x00\x00\x00WAVEfmt ").decode()}
gemini_video_inline = {"mimeType": "video/mp4", "data": base64.b64encode(b"\x00\x00\x00\x18ftypisom").decode()}
class FakeGeminiPipeline:
    def process(self, media, request_id):
        if media.kind == "audio":
            return {"kind": "audio", "transcript": [{"start": 0, "end": 1, "text": "hello gemini"}], "sounds": []}
        return {"kind": "video", "duration": 1.0, "audio": {"duration": 1.0, "transcript": [], "sounds": [{"start": 0, "end": 1, "labels": [{"label": "Sine wave", "score": 0.9}]}]}, "frames": [{"timestamp": 0, "data_url": "data:image/jpeg;base64,AA=="}], "contact_sheet": None}
gemini_payload = {
    "systemInstruction": {"parts": [{"text": "system gemini"}]},
    "contents": [{"role": "user", "parts": [{"text": "describe"}, {"inlineData": gemini_audio_inline}, {"inlineData": gemini_video_inline}]}],
    "tools": [{"functionDeclarations": [{"name": "get_status", "description": "status", "parametersJsonSchema": {"type": "object", "properties": {}}}]}],
    "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
    "generationConfig": {"maxOutputTokens": 128, "temperature": 0.1, "topP": 0.9, "stopSequences": ["END"]},
}
converted_gemini = gateway.gemini_request_to_openai(gemini_payload, "nano", FakeGeminiPipeline(), "test", stream=True)
check(converted_gemini["model"] == "nano" and converted_gemini["stream"] is True, "Gemini model/stream mapping")
check(converted_gemini["stream_options"] == {"include_usage": True}, "Gemini stream usage mapping")
check(converted_gemini["messages"][0] == {"role": "system", "content": "system gemini"}, "Gemini system instruction")
check(converted_gemini["messages"][1]["role"] == "user", "Gemini user role")
user_parts = converted_gemini["messages"][1]["content"]
check(any(part.get("type") == "text" and "hello gemini" in part.get("text", "") for part in user_parts), "Gemini audio inlineData rewrite")
check(any(part.get("type") == "image_url" and part["image_url"]["url"].startswith("data:image/jpeg") for part in user_parts), "Gemini video inlineData frames")
check(any("Sine wave" in part.get("text", "") for part in user_parts if part.get("type") == "text"), "Gemini video audio description")
check(converted_gemini["tools"][0]["function"]["name"] == "get_status", "Gemini tool declaration mapping")
check(converted_gemini["tool_choice"] == "auto", "Gemini tool choice mapping")
check(converted_gemini["max_tokens"] == 128 and converted_gemini["temperature"] == 0.1 and converted_gemini["top_p"] == 0.9 and converted_gemini["stop"] == ["END"], "Gemini generation config mapping")
tool_history = {"contents": [
    {"role": "model", "parts": [{"functionCall": {"id": "call_1", "name": "get_status", "args": {}}}]},
    {"role": "user", "parts": [{"functionResponse": {"id": "call_1", "name": "get_status", "response": {"name": "get_status", "content": "{\"ok\":true}"}}}]},
]}
tool_converted = gateway.gemini_request_to_openai(tool_history, "nano", FakeGeminiPipeline(), "test", stream=False)
check(tool_converted["messages"][0]["tool_calls"][0]["id"] == "call_1", "Gemini functionCall to assistant tool_calls")
check(tool_converted["messages"][1] == {"role": "tool", "tool_call_id": "call_1", "content": "{\"ok\":true}"}, "Gemini functionResponse to tool message")
translator = gateway.GeminiStreamTranslator("nano")
stream_events = []
stream_events += translator.feed({"choices": [{"delta": {"reasoning_content": "think"}}]})
stream_events += translator.feed({"choices": [{"delta": {"content": "Hi"}}]})
stream_events += translator.feed({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "get_status", "arguments": "{\"x\":1}"}}]}}]})
stream_events += translator.feed({"choices": [{"finish_reason": "tool_calls", "delta": {}}]})
stream_events += translator.feed({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "completion_tokens_details": {"reasoning_tokens": 2}}})
stream_events += translator.finish()
check(stream_events[0]["candidates"][0]["content"]["parts"][0].get("thought") is True, "Gemini stream reasoning to thought")
check(stream_events[1]["candidates"][0]["content"]["parts"][0]["text"] == "Hi", "Gemini stream text delta")
check(any("functionCall" in p and p["functionCall"]["id"] == "call_1" and p["functionCall"]["args"] == {"x": 1} for e in stream_events for p in e.get("candidates", [{}])[0].get("content", {}).get("parts", [])), "Gemini stream tool call")
final_event = stream_events[-1]
check(final_event["candidates"][0]["finishReason"] == "STOP", "Gemini stream finish reason")
check(final_event["usageMetadata"]["promptTokenCount"] == 10 and final_event["usageMetadata"]["candidatesTokenCount"] == 3 and final_event["usageMetadata"]["thoughtsTokenCount"] == 2, "Gemini stream usage mapping")
nonstream_gemini = gateway.openai_response_to_gemini({"choices": [{"message": {"content": "hello", "tool_calls": [{"id": "call_2", "type": "function", "function": {"name": "get_status", "arguments": "{\"a\": 2}"}}]}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7}}, "nano")
check(nonstream_gemini["candidates"][0]["content"]["parts"][1]["functionCall"]["args"] == {"a": 2}, "Gemini non-stream response mapping")
# Gateway upgrade: precise timestamps, adaptive video sampling, and richer audio features
check(gateway.format_time_precise(1.25) == "00:01.25", "precise timestamp formatting")
import numpy as np
pipeline = gateway.MediaPipeline()
time_axis = np.arange(gateway.SAMPLE_RATE, dtype=np.float32) / gateway.SAMPLE_RATE
sine = (np.sin(2 * np.pi * 220 * time_axis) * 0.5).astype(np.float32)
sine_features = pipeline._audio_features(sine)
check("rms_db" in sine_features and "pitch_hz" in sine_features, "audio features include energy and pitch")
check(180 <= sine_features["pitch_hz"] <= 260, "pitch estimate tracks a 220 Hz sine")
silence_features = pipeline._audio_features(np.zeros(gateway.SAMPLE_RATE, dtype=np.float32))
check("rms_db" in silence_features and "pitch_hz" not in silence_features, "silence has energy but no pitch")
sampler = gateway.MediaPipeline()
sampler._scene_change_times = lambda path: [{"timestamp": 1.25, "score": 0.8}, {"timestamp": 2.5, "score": 0.4}]
sampling = sampler._plan_video_sampling(Path("unused"), 4.0)
check(6 <= sampling["frame_count"] <= gateway.VIDEO_MAX_FRAMES, "adaptive sampling honors frame bounds")
check(sampling["timestamps"][0] == 0 and abs(sampling["timestamps"][-1] - 3.95) < 1e-6, "adaptive sampling includes safe endpoints")
check(any(abs(timestamp - 1.25) < 0.001 for timestamp in sampling["timestamps"]), "scene-change timestamp is included")
long_sampling = sampler._plan_video_sampling(Path("unused"), 120.0)
check(long_sampling["frame_count"] <= gateway.VIDEO_MAX_FRAMES, "long video respects max frame cap")
rich_audio = {
    "duration": 2.0,
    "transcript": [{"start": 0, "end": 1, "text": "hello"}],
    "sounds": [{"start": 1, "end": 2, "labels": [{"label": "Sine wave", "score": 0.9}], "features": {"rms_db": -12.0, "pitch_hz": 220.0}}],
    "words": [{"start": 0.1, "end": 0.5, "text": "hello"}],
    "language": "en",
    "features": {"rms_db": -20.0},
    "metadata": {"language": "en", "word_count": 1},
}
rich_texts = [part["text"] for part in gateway.audio_parts(rich_audio)]
check(any("Audio words with timestamps" in text and "hello@00:00.10" in text for text in rich_texts), "word timestamps are included")
check(any("Audio timeline" in text and "00:01.00" in text for text in rich_texts), "precise audio timeline is included")
check(any("Audio metadata" in text and "language=en" in text for text in rich_texts), "audio metadata is included")
check(any("pitch 220.0 Hz" in text for text in rich_texts), "pitch feature reaches the model")
video_result = {
    "kind": "video",
    "duration": 4.0,
    "frames": [{"timestamp": 1.25, "data_url": "data:image/jpeg;base64,AA=="}],
    "audio": {"duration": 4.0, "transcript": [], "sounds": []},
    "sampling": {"fps": 2.0, "max_frames": 16, "scene_changes": [{"timestamp": 1.25, "score": 0.8}], "mode": "adaptive+scene"},
}
video_texts = [part["text"] for part in gateway.result_to_parts(video_result) if part.get("type") == "text"]
check(any("adaptive timing" in text and "Scene-change frames at 00:01.25" in text for text in video_texts), "video sampling metadata reaches the model")
check(any("[Video frame, 00:01.25]" in text for text in video_texts), "precise video frame timestamp reaches the model")
print("UNIT_TESTS_PASS")
