import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8781"
MODEL = "nemochonk-nano-95b-a7b-preview-ablit"
LARGE_MKV = Path(r"C:\Users\user\Videos\2025-01-11 12-29-51.mkv")
URL = "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4"
RESULTS = Path(r"C:\Users\user\AppData\Local\Temp\opencode\windows-router-reference-results.json")

assert LARGE_MKV.is_file(), LARGE_MKV
print("LARGE_MKV_BYTES", LARGE_MKV.stat().st_size)


def post(path, payload, timeout=600):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def chat_answer(raw):
    value = json.loads(raw)
    message = value["choices"][0]["message"]
    content = message.get("content", "")
    if isinstance(content, list):
        text = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    else:
        text = content if isinstance(content, str) else ""
    return text, bool(message.get("tool_calls"))


def gemini_answer(raw):
    value = json.loads(raw)
    candidate = value["candidates"][0]
    parts = (candidate.get("content") or {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str))
    has_function_call = any(isinstance(part, dict) and ("functionCall" in part or "function_call" in part) for part in parts)
    return text, has_function_call


def run_case(name, path, payload, parser, markers):
    status, raw = post(path, payload)
    text, has_tools = parser(raw) if status == 200 else ("", False)
    if status != 200:
        text = raw.decode("utf-8", "replace")[:1000]
    result = {"status": status, "text": text[:1200], "has_tools": has_tools, "ok": status == 200 and bool(text) and not has_tools and any(marker in text.lower() for marker in markers)}
    results[name] = result
    print(name, json.dumps(result, ensure_ascii=False))
    if not result["ok"]:
        raise SystemExit(1)


results = {}
path_note = f"File on disk: {LARGE_MKV} (261.2 MB). Its content is not in this message. Read what you need from it with your tools.\nDescribe the colors, scene changes, and audio in the video."
run_case(
    "chat_large_mkv",
    "/v1/chat/completions",
    {"model": MODEL, "messages": [{"role": "user", "content": [{"type": "text", "text": path_note}]}], "stream": False, "temperature": 0, "max_tokens": 1024},
    chat_answer,
    ["gameplay", "axe", "monster", "hooded"],
)
run_case(
    "gemini_large_mkv_native_shape",
    "/v1beta/models/nemochonk-nano-95b-a7b-preview-ablit:generateContent",
    {
        "contents": [{"role": "user", "parts": [{"text": path_note}]}],
        "tools": [{"functionDeclarations": [{"name": "shell", "description": "shell tool", "parametersJsonSchema": {"type": "object", "properties": {}}}]}],
        "generationConfig": {"maxOutputTokens": 1024, "temperature": 0},
    },
    gemini_answer,
    ["gameplay", "axe", "monster", "hooded"],
)
run_case(
    "chat_url_video",
    "/v1/chat/completions",
    {"model": MODEL, "messages": [{"role": "user", "content": [{"type": "text", "text": f"Watch {URL} and describe the video and audio."}]}], "stream": False, "temperature": 0, "max_tokens": 1024},
    chat_answer,
    ["flower", "bud", "petal"],
)
run_case(
    "gemini_url_video_native_shape",
    "/v1beta/models/nemochonk-nano-95b-a7b-preview-ablit:generateContent",
    {
        "contents": [{"role": "user", "parts": [{"text": f"Watch {URL} and describe the video and audio."}]}],
        "generationConfig": {"maxOutputTokens": 1024, "temperature": 0},
    },
    gemini_answer,
    ["flower", "bud", "petal"],
)
RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
print("WINDOWS_ROUTER_REFERENCES_PASS")
