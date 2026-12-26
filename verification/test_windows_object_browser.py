import base64
import json
import time
import urllib.request
from pathlib import Path

VIDEO = Path(r"C:\Users\user\Videos\Captures\Object Browser - Google Chrome 2023-11-10 20-03-06.mp4")
BASE = "http://127.0.0.1:8781/v1beta/models/nemochonk-nano-95b-a7b-preview-ablit:streamGenerateContent?alt=sse"
MODEL = "nemochonk-nano-95b-a7b-preview-ablit"
TOOLS = [{"functionDeclarations": [{"name": "shell", "description": "shell tool", "parametersJsonSchema": {"type": "object", "properties": {}}}]}]


def post(payload, timeout=300):
    request = urllib.request.Request(BASE, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    started = time.monotonic()
    texts = []
    has_call = False
    with urllib.request.urlopen(request, timeout=timeout) as response:
        for line in response:
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            for candidate in event.get("candidates", []):
                for part in (candidate.get("content") or {}).get("parts", []):
                    if not isinstance(part, dict):
                        continue
                    if "functionCall" in part or "function_call" in part:
                        has_call = True
                    if isinstance(part.get("text"), str) and not part.get("thought"):
                        texts.append(part["text"])
    return "".join(texts), has_call, round(time.monotonic() - started, 1)


assert VIDEO.is_file(), VIDEO
raw = VIDEO.read_bytes()
inline = {"mimeType": "video/mp4", "data": base64.b64encode(raw).decode()}
first_contents = [{"role": "user", "parts": [{"text": "what do you see and hear here?"}, {"inlineData": inline}]}]
first_text, first_call, first_seconds = post({"contents": first_contents, "tools": TOOLS, "generationConfig": {"maxOutputTokens": 1024, "temperature": 0}})
print("FIRST_SECONDS", first_seconds, "HAS_TOOL_CALL", first_call, "TEXT", first_text[:500])
assert len(first_text.strip()) >= 40 and not first_call, "first media response should be a substantive final answer"

second_contents = first_contents + [{"role": "model", "parts": [{"text": first_text}]}, {"role": "user", "parts": [{"text": "thats it? i want every step that guy did, what he did, etc"}]}]
second_text, second_call, second_seconds = post({"contents": second_contents, "tools": TOOLS, "generationConfig": {"maxOutputTokens": 1024, "temperature": 0}})
print("SECOND_SECONDS", second_seconds, "HAS_TOOL_CALL", second_call, "TEXT", second_text[:700])
assert second_text and not second_call, "follow-up should be a final answer without tool calls"
assert second_seconds < 60, f"follow-up too slow: {second_seconds}s"

third_contents = second_contents + [{"role": "model", "parts": [{"text": second_text}]}, {"role": "user", "parts": [{"text": "At 00:14, what exact code text is highlighted in the editor? Inspect that frame."}]}]
third_text, third_call, third_seconds = post({"contents": third_contents, "tools": TOOLS, "generationConfig": {"maxOutputTokens": 512, "temperature": 0}})
print("VISUAL_SECONDS", third_seconds, "HAS_TOOL_CALL", third_call, "TEXT", third_text[:500])
assert len(third_text.strip()) >= 40 and not third_call, "visual follow-up should answer without leaking a tool call"
assert third_seconds < 60, f"visual follow-up too slow: {third_seconds}s"

fourth_contents = third_contents + [{"role": "model", "parts": [{"text": third_text}]}, {"role": "user", "parts": [{"text": "Reply with exactly DIRECT_TEXT_OK."}]}]
fourth_text, fourth_call, fourth_seconds = post({"contents": fourth_contents, "tools": TOOLS, "generationConfig": {"maxOutputTokens": 128, "temperature": 0}})
print("DIRECT_SECONDS", fourth_seconds, "HAS_TOOL_CALL", fourth_call, "TEXT", fourth_text[:300])
assert "DIRECT_TEXT_OK" in fourth_text and not fourth_call, "unrelated follow-up should answer directly"
assert fourth_seconds < 20, f"unrelated follow-up too slow: {fourth_seconds}s"
print("OBJECT_BROWSER_REGRESSION_PASS")
