import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8781"
MODEL = "nemochonk-nano-95b-a7b-preview-ablit"
URL = "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4"
RESULTS = Path("/home/fahad/omni-benchmark/box-router-reference-results.json")


def post(path, payload):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def chat_answer(raw):
    value = json.loads(raw)
    message = value["choices"][0]["message"]
    content = message.get("content", "")
    text = "".join(part.get("text", "") for part in content if isinstance(part, dict)) if isinstance(content, list) else content
    return text if isinstance(text, str) else "", bool(message.get("tool_calls"))


def gemini_answer(raw):
    value = json.loads(raw)
    parts = (value["candidates"][0].get("content") or {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str))
    has_call = any(isinstance(part, dict) and ("functionCall" in part or "function_call" in part) for part in parts)
    return text, has_call


def run(name, path, payload, parser):
    status, raw = post(path, payload)
    text, has_tools = parser(raw) if status == 200 else ("", False)
    if status != 200:
        text = raw.decode("utf-8", "replace")[:1000]
    ok = status == 200 and bool(text) and not has_tools and any(word in text.lower() for word in ["flower", "bud", "petal"])
    results[name] = {"status": status, "ok": ok, "has_tools": has_tools, "text": text[:1200]}
    print(name, json.dumps(results[name], ensure_ascii=False))
    if not ok:
        raise SystemExit(1)


results = {}
run("chat_url", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": [{"type": "text", "text": f"Watch {URL} and describe the video and audio."}]}], "stream": False, "temperature": 0, "max_tokens": 1024}, chat_answer)
run("gemini_url_native_shape", "/v1beta/models/nemochonk-nano-95b-a7b-preview-ablit:generateContent", {"contents": [{"role": "user", "parts": [{"text": f"Watch {URL} and describe the video and audio."}]}], "tools": [{"functionDeclarations": [{"name": "shell", "parametersJsonSchema": {"type": "object", "properties": {}}}]}], "generationConfig": {"maxOutputTokens": 1024, "temperature": 0}}, gemini_answer)
RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
print("BOX_ROUTER_REFERENCES_PASS")
