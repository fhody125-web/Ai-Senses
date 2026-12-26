import json
import urllib.error
import urllib.request

payload = {"model": "nemochonk-nano-95b-a7b-preview-ablit", "messages": [{"role": "user", "content": [{"type": "text", "text": "File on disk: C:\\Users\\user\\Videos\\missing-reference.mp4 (1.0 MB). Describe the video."}]}], "stream": False, "temperature": 0, "max_tokens": 128}
request = urllib.request.Request("http://127.0.0.1:8781/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(request, timeout=300) as response:
        status = response.status
        raw = response.read()
except urllib.error.HTTPError as error:
    status = error.code
    raw = error.read()
print("MISSING_REFERENCE_STATUS", status, "BYTES", len(raw))
if status != 200:
    print(raw.decode("utf-8", "replace")[:1000])
    raise SystemExit(1)
print("MISSING_REFERENCE_FALLBACK_PASS")
