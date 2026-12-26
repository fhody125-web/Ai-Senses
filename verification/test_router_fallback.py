import base64
import json
import urllib.request
from pathlib import Path

raw = Path("/home/fahad/crucible-media-gateway/tests/fixtures/speech.wav").read_bytes()
part = {"type": "input_audio", "input_audio": {"data": base64.b64encode(raw).decode(), "format": "wav"}}
payload = {"model": "nemochonk-nano-95b-a7b-preview-ablit", "messages": [{"role": "user", "content": [{"type": "text", "text": "Transcribe the attached speech audio."}, part]}], "stream": False, "temperature": 0, "max_tokens": 512}
request = urllib.request.Request("http://127.0.0.1:8782/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=300) as response:
    body = json.loads(response.read())
text = body["choices"][0]["message"]["content"]
print("STATUS", response.status, "FELLOW", "fellow Americans" in text.lower(), "TEXT", text[:500])
if "fellow americans" not in text.lower():
    raise SystemExit(1)
print("ROUTER_FALLBACK_PASS")
