import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

base = sys.argv[1]
password = Path(sys.argv[2]).read_text(encoding="utf-8").split("server password ", 1)[1].split()[0].strip()
prompt_text = sys.argv[3]
model_id = sys.argv[4]
provider_id = sys.argv[5] if len(sys.argv) > 5 else "crucible-omni"
auth = "Basic " + base64.b64encode(("opencode:" + password).encode()).decode()


def request(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json", "Authorization": auth}, method=method)
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        return response.status, json.loads(raw) if raw else None


status, created = request("POST", "/api/session", {"title": "Gemini tool loop probe", "model": {"providerID": provider_id, "id": model_id}, "permissions": [{"action": "tool.use", "resource": "*", "effect": "allow"}]})
sid = created["data"]["id"]
print("SESSION", sid, flush=True)
request("POST", f"/api/session/{sid}/prompt", {"text": prompt_text})
started = time.monotonic()
while time.monotonic() - started < 240:
    time.sleep(2)
    _, detail = request("GET", f"/api/session/{sid}")
    payload = detail.get("data", detail) if isinstance(detail, dict) else {}
    times = payload.get("time", {}) if isinstance(payload, dict) else {}
    _, msg_response = request("GET", f"/api/session/{sid}/message")
    messages = msg_response.get("data", msg_response) if isinstance(msg_response, dict) else msg_response
    assistant = [m for m in messages if isinstance(m, dict) and m.get("type") == "assistant"]
    texts = []
    tools = []
    for message in assistant:
        for part in message.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(part.get("text", ""))
            elif part.get("type") == "tool":
                tools.append({"name": part.get("name"), "status": (part.get("state") or {}).get("status")})
    if texts and times.get("idle") and not (times.get("busy") and times["busy"] > times["idle"]):
        time.sleep(1)
        print("TOOLS", json.dumps(tools, ensure_ascii=False), flush=True)
        print("ASSISTANT_TEXT", "".join(texts), flush=True)
        print("ELAPSED", round(time.monotonic() - started, 1), flush=True)
        break
else:
    print("TIMEOUT", json.dumps(messages, ensure_ascii=False)[:3000], flush=True)
    raise SystemExit(1)
