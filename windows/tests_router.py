import base64
import copy
import json

import gateway
import omni_router as router


def check(condition, message):
    if not condition:
        raise AssertionError(message)


text, parsed = router.parse_omni_content("```json\n{\"a\": 1}\n```")
check(parsed == {"a": 1}, "Omni JSON code fence parsing")
check(router.description_text({"json": {"a": 1}, "text": "raw"}) == '{"a":1}', "structured description serialization")
check(router.packet_text({"parts": [{"text": "exact timestamps"}, {"image_url": {"url": "data:image/jpeg;base64,AA"}}]}) == "exact timestamps", "Gateway packet text extraction")
check("Gateway analysis" in router.description_text({"json": {"a": 1}, "analysis": "exact timestamps"}), "Gateway analysis reaches Nano description")

gemini_payload = {"contents": [{"role": "user", "parts": [{"text": "x"}, {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(b"RIFFtest").decode()}}]}]}
check(router.gemini_has_media(payload=gemini_payload), "Gemini media detection")
replaced, media = router.replace_gemini_media(gemini_payload)
check(len(media) == 1 and media[0].kind == "audio", "Gemini media extraction")
check(replaced["contents"][0]["parts"][1] == {"text": "__OMNI_MEDIA_0__"}, "Gemini media placeholder")
converted = gateway.gemini_request_to_openai(replaced, "nano", None, "test", stream=False)
check(converted["messages"][0]["content"][0]["text"] == "x", "Gemini text preservation")
converted = router.replace_placeholders(converted, ["DESCRIPTION"])
check(any("Omni media description" in part.get("text", "") and "DESCRIPTION" in part.get("text", "") for message in converted["messages"] for part in message.get("content", []) if isinstance(part, dict)), "Omni description substitution")

wav = base64.b64encode(b"wav-test").decode()
audio_part = {"type": "input_audio", "input_audio": {"data": wav, "format": "wav"}}
chat_payload = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": "x"}, audio_part]}]}
original = copy.deepcopy(chat_payload)
media = router.extract_chat_media(chat_payload)
check(len(media) == 1 and media[0].kind == "audio", "Chat media extraction")
modified = router.replace_chat_media(chat_payload, ["DESCRIPTION"])
check(modified["messages"][0]["content"][1]["type"] == "text", "Chat media replaced by text")
check("Omni media description" in modified["messages"][0]["content"][1]["text"] and "DESCRIPTION" in modified["messages"][0]["content"][1]["text"], "Chat Omni description inserted")
check(chat_payload == original, "Chat payload remains immutable")
# Path-note and URL reference support
import tempfile
from pathlib import Path

path_note = "File on disk: C:\\Users\\user\\Videos\\clip.mkv (261.2 MB). Its content is not in this message. Read what you need from it with your tools."
check(router.text_references(path_note) == ["C:\\Users\\user\\Videos\\clip.mkv"], "OpenChamber path-note extraction")
check(router.text_references("Watch https://example.com/clip.mp4 now") == ["https://example.com/clip.mp4"], "HTTP video URL extraction")
with tempfile.TemporaryDirectory() as temp:
    media_path = Path(temp) / "clip.wav"
    media_path.write_bytes(b"RIFFtest")
    chat_with_note = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": f"File on disk: {media_path} (1.0 KB). Its content is not in this message."}]}]}
    prepared, media = router.prepare_chat_references(chat_with_note)
    check(len(media) == 1 and media[0].kind == "audio", "Path-note media loading")
    check(any(part.get("text") == "__OMNI_MEDIA_0__" for message in prepared["messages"] for part in message.get("content", []) if isinstance(part, dict)), "Path-note placeholder insertion")
    replaced = router.replace_placeholders(prepared, ["DESCRIPTION"])
    check(any("Omni media description" in part.get("text", "") and "DESCRIPTION" in part.get("text", "") for message in replaced["messages"] for part in message.get("content", []) if isinstance(part, dict)), "Path-note description substitution")
    # OpenChamber sends Gemini text parts as {"text": ...}, without a type field.
    gemini_with_note = {"contents": [{"role": "user", "parts": [{"text": f"File on disk: {media_path} (1.0 KB). Its content is not in this message."}]}]}
    prepared_gemini, gemini_media = router.prepare_gemini_references(gemini_with_note)
    check(len(gemini_media) == 1 and gemini_media[0].kind == "audio", "Gemini path-note media loading without a type field")
    check(any(part.get("text") == "__OMNI_MEDIA_0__" for item in prepared_gemini["contents"] for part in item.get("parts", []) if isinstance(part, dict)), "Gemini path-note placeholder insertion")
    old_limit = router.MAX_REFERENCE_BYTES
    router.MAX_REFERENCE_BYTES = 4
    try:
        try:
            router.load_reference(str(media_path))
            raise AssertionError("reference size limit should fail")
        except gateway.MediaError:
            pass
    finally:
        router.MAX_REFERENCE_BYTES = old_limit
    try:
        router.load_reference(str(Path(temp) / "missing.mp4"))
        raise AssertionError("missing reference should fail")
    except gateway.MediaError as error:
        check(error.code == "media_not_found", "Missing path note returns media_not_found")

# HTTP/video references must work in both chat and native Gemini payloads.
original_load_reference = router.load_reference
url_calls = []
def fake_load_reference(uri):
    url_calls.append(uri)
    return gateway.MediaInput("video", "video/mp4", b"video-test", "clip.mp4")
router.load_reference = fake_load_reference
try:
    url = "https://example.com/clip.mp4?download=1"
    chat_url = {"messages": [{"role": "user", "content": [{"type": "text", "text": f"Describe {url}"}]}]}
    prepared_chat, chat_media = router.prepare_chat_references(chat_url)
    check(len(chat_media) == 1 and chat_media[0].kind == "video", "Chat HTTP video reference loading")
    gemini_url = {"contents": [{"role": "user", "parts": [{"text": f"Describe {url}"}]}]}
    prepared_gemini_url, gemini_url_media = router.prepare_gemini_references(gemini_url)
    check(len(gemini_url_media) == 1 and gemini_url_media[0].kind == "video", "Gemini HTTP video reference loading")
    check(url_calls == [url, url], "HTTP references are loaded once per prompt")
finally:
    router.load_reference = original_load_reference

with_system = {"messages": [{"role": "system", "content": "Original system prompt."}, {"role": "user", "content": [{"type": "text", "text": "Describe the video."}]}]}
instructed = router.with_media_instruction(with_system)
check(sum(message.get("role") == "system" for message in instructed["messages"]) == 1, "Media instruction does not duplicate system messages")
check("Original system prompt." in instructed["messages"][0]["content"] and router.MEDIA_INSTRUCTION in instructed["messages"][0]["content"], "Media instruction merges with existing system prompt")

media_tools = {"messages": [{"role": "user", "content": [{"type": "text", "text": "Describe the video."}]}], "tools": [{"type": "function"}], "tool_choice": "auto"}
check(router.media_description_request(media_tools), "Media description request detection")
stripped_tools = router.strip_media_tools(media_tools)
check("tools" not in stripped_tools and "tool_choice" not in stripped_tools, "Nano media requests strip tool loop")
check(router.COMPRESSION_VIDEO_WIDTH >= 960, "router compression width increased")
check(router.COMPRESSION_VIDEO_FPS >= 30, "router compression fps increased")
check("chronological order" in router.omni_prompt("video"), "video prompt asks for step-by-step actions")

# Historical media stays available through the model-controlled omni_media tool.
inline_video = {"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(b"video-test").decode()}}
gemini_history = {"contents": [
    {"role": "user", "parts": [{"text": "what do you see?"}, inline_video]},
    {"role": "model", "parts": [{"text": "It shows a test."}]},
    {"role": "user", "parts": [{"text": "Write a Python function to reverse a string."}]},
], "tools": [{"functionDeclarations": [{"name": "shell"}]}]}
check(not router.gemini_latest_turn_has_media(gemini_history), "Gemini follow-up has no new media")
check(router.gemini_history_has_media(gemini_history), "Gemini history media is detected")
stripped_gemini = router.strip_gemini_media_for_direct(gemini_history)
check(not router.gemini_has_media(stripped_gemini), "Direct Gemini turn omits historical media")
converted_direct = gateway.gemini_request_to_openai(stripped_gemini, "nano", None, "test", stream=False)
check("tools" in converted_direct and converted_direct["tools"][0]["function"]["name"] == "shell", "Direct Gemini turn keeps tools")
check(any(router.DIRECT_MEDIA_NOTE in part.get("text", "") for message in converted_direct["messages"] for part in message.get("content", []) if isinstance(part, dict)), "Direct Gemini turn marks omitted history media")
with_media_tool = router.add_media_tools(converted_direct)
check(any(tool["function"]["name"] == "view_media" for tool in with_media_tool["tools"]), "Gemini history media adds view_media tool")
check(any(tool["function"]["name"] == "omni_media" for tool in with_media_tool["tools"]), "Gemini history media adds omni_media tool")
check(any(tool["function"]["name"] == "shell" for tool in with_media_tool["tools"]), "Gemini media tools preserve existing tools")
view_tool = next(tool for tool in with_media_tool["tools"] if tool["function"]["name"] == "view_media")
check("time" in view_tool["function"]["parameters"]["properties"], "view_media exposes frame time parameter")
check(router.OMNI_MEDIA_TOOL_INSTRUCTION in with_media_tool["messages"][0]["content"], "Media tool instruction is added")
gemini_new_media = copy.deepcopy(gemini_history)
gemini_new_media["contents"][-1]["parts"].append(inline_video)
check(router.gemini_latest_turn_has_media(gemini_new_media), "New Gemini media is detected in the latest turn")

chat_history = {"model": "m", "messages": [
    {"role": "user", "content": [{"type": "text", "text": "what do you see?"}, audio_part]},
    {"role": "assistant", "content": "It is a test."},
    {"role": "user", "content": [{"type": "text", "text": "Write a Python function."}]},
], "tools": [{"type": "function", "function": {"name": "shell"}}]}
check(not router.chat_latest_turn_has_media(chat_history), "Chat follow-up has no new media")
check(router.chat_history_has_media(chat_history), "Chat history media is detected")
stripped_chat = router.strip_chat_media_for_direct(chat_history)
check(not any(router.chat_part_is_media(part) for part in stripped_chat["messages"][0]["content"]), "Direct chat turn omits historical media")
check(stripped_chat["tools"] == chat_history["tools"], "Direct chat turn keeps tools")
check(any(part.get("text") == router.DIRECT_MEDIA_NOTE for part in stripped_chat["messages"][0]["content"]), "Direct chat turn marks omitted history media")
chat_with_media_tool = router.add_media_tools(stripped_chat)
check(any(tool["function"]["name"] == "view_media" for tool in chat_with_media_tool["tools"]), "Chat history media adds view_media tool")
check(any(tool["function"]["name"] == "omni_media" for tool in chat_with_media_tool["tools"]), "Chat history media adds omni_media tool")
check(any(tool.get("function", {}).get("name") == "shell" for tool in chat_with_media_tool["tools"]), "Chat media tools preserve existing tools")
chat_new_media = copy.deepcopy(chat_history)
chat_new_media["messages"][-1]["content"].append(audio_part)
check(router.chat_latest_turn_has_media(chat_new_media), "New chat media is detected in the latest turn")

# view_media can request the nearest sampled frame for a specific time.
check(1 <= router.VIEW_MEDIA_DEFAULT_FRAMES <= 8, "view_media default frame set is bounded")
check(router.parse_media_time(14.5) == 14.5, "numeric media time parsing")
check(router.parse_media_time("00:14") == 14.0, "mm:ss media time parsing")
check(router.parse_media_time("1:02.5") == 62.5, "h:mm media time parsing")
frame_packet = {"parts": [
    {"type": "text", "text": "[Video sampling] sampled frames"},
    {"type": "text", "text": "[Video frame, 00:12.00] Frame 1."},
    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}},
    {"type": "text", "text": "[Video frame, 00:14.00] Frame 2."},
    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,BB=="}},
    {"type": "text", "text": "[Audio description] Silence"},
]}
selected_parts = router.select_visual_parts(frame_packet, [14.5])
check(any(isinstance(part, dict) and "nearest sampled frame at 14s" in part.get("text", "") for part in selected_parts), "view_media selects nearest frame time")
frame_urls = [part["image_url"]["url"] for part in selected_parts if isinstance(part, dict) and part.get("type") == "image_url"]
check(frame_urls == ["data:image/jpeg;base64,BB=="], "view_media returns only the selected frame")
all_parts = router.select_visual_parts(frame_packet, [])
check(len([part for part in all_parts if isinstance(part, dict) and part.get("type") == "image_url"]) == 2, "view_media without time returns sampled frames")
many_packet = {"parts": [{"type": "text", "text": "[Video sampling] sampled frames"}]}
for index in range(16):
    many_packet["parts"].append({"type": "text", "text": f"[Video frame, 00:{index:02d}.00] Frame {index + 1}."})
    many_packet["parts"].append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{index:02d}=="}})
limited_parts = router.select_visual_parts(many_packet, [])
limited_images = [part for part in limited_parts if isinstance(part, dict) and part.get("type") == "image_url"]
check(len(limited_images) == router.VIEW_MEDIA_DEFAULT_FRAMES, "view_media default output honors frame limit")
print("ROUTER_UNIT_TESTS_PASS")
