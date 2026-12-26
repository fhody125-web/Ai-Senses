import base64
import json
import urllib.request
from pathlib import Path

raw = Path(r"C:\Users\user\AppData\Local\Temp\opencode\media-gateway-fixtures\short_video.mp4").read_bytes()
prompt = "Describe all visual scenes, scene changes, and audio in the video. Return JSON with scene_changes as a list of timestamps in seconds and descriptions, plus audio_description and visual_description."
payload = {"model": "LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M", "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}}]}], "stream": False, "temperature": 0, "max_tokens": 1024}
request = urllib.request.Request("http://127.0.0.1:8081/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=300) as response:
    body = json.loads(response.read())
content = body["choices"][0]["message"]["content"].strip()
candidate = content
if candidate.startswith("```"):
    lines = candidate.splitlines()[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    candidate = "\n".join(lines).strip()
parsed = json.loads(candidate)
assert isinstance(parsed, dict) and parsed, parsed
print("OMNI_STRUCTURED_PASS", "keys=", sorted(parsed.keys()), "content_prefix=", content[:300])
