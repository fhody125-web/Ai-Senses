import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8781"
MODEL = "nemochonk-nano-95b-a7b-preview-ablit"
FIXTURES = Path("/home/fahad/crucible-media-gateway/tests/fixtures")


def post(path, payload, timeout=300):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, response.headers.get("Content-Type"), raw
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Content-Type"), error.read()


def chat_payload(text, part=None, stream=False):
    content = [{"type": "text", "text": text}]
    if part is not None:
        content.append(part)
    return {"model": MODEL, "messages": [{"role": "user", "content": content}], "stream": stream, "temperature": 0, "max_tokens": 512}


def audio_part():
    raw = (FIXTURES / "speech.wav").read_bytes()
    return {"type": "input_audio", "input_audio": {"data": base64.b64encode(raw).decode(), "format": "wav"}}


def video_part():
    raw = Path("/home/fahad/omni-benchmark/eval_scene_changes.mp4").read_bytes()
    return {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}}


def answer_text(raw):
    value = json.loads(raw)
    message = value["choices"][0]["message"]
    content = message.get("content", "")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def gemini_text(raw):
    texts = []
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:].strip())
        except Exception:
            continue
        for candidate in event.get("candidates", []):
            for part in (candidate.get("content") or {}).get("parts", []):
                if isinstance(part, dict) and isinstance(part.get("text"), str) and not part.get("thought"):
                    texts.append(part["text"])
    return "".join(texts)


results = {}
status, _, raw = post("/v1/chat/completions", chat_payload("Reply with exactly ROUTER_TEXT_OK."))
text = answer_text(raw) if status == 200 else ""
results["text"] = {"status": status, "ok": status == 200 and "ROUTER_TEXT_OK" in text, "text": text[:300]}
print("TEXT", results["text"])

status, _, raw = post("/v1/chat/completions", chat_payload("Transcribe the attached speech audio and return only the transcript.", audio_part()))
text = answer_text(raw) if status == 200 else ""
results["audio"] = {"status": status, "ok": status == 200 and "fellow americans" in text.lower(), "text": text[:500]}
print("AUDIO", results["audio"])

status, _, raw = post("/v1/chat/completions", chat_payload("Describe the colors, scene changes, and audio in the video.", video_part()))
text = answer_text(raw) if status == 200 else ""
results["video"] = {"status": status, "ok": status == 200 and any(word in text.lower() for word in ["red", "blue", "green", "color"]), "text": text[:800]}
print("VIDEO", results["video"])

gemini_payload = {"contents": [{"role": "user", "parts": [{"text": "Reply with exactly ROUTER_GEMINI_OK."}]}], "generationConfig": {"maxOutputTokens": 1024, "temperature": 0}}
status, content_type, raw = post("/v1beta/models/nemochonk-nano-95b-a7b-preview-ablit:streamGenerateContent?alt=sse", gemini_payload)
text = raw.decode("utf-8", "replace")
gemini_answer = gemini_text(raw)
results["gemini"] = {"status": status, "ok": status == 200 and "ROUTER_GEMINI_OK" in gemini_answer, "content_type": content_type, "excerpt": gemini_answer[:500]}
print("GEMINI", results["gemini"])

Path("/home/fahad/omni-benchmark/router-integration-results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
if not all(item["ok"] for item in results.values()):
    raise SystemExit(1)
print("ROUTER_INTEGRATION_PASS")
