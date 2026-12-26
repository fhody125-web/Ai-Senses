import base64
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"C:\Users\user\AppData\Local\Temp\opencode\omni-router-windows")
PYTHON = r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe"
SPEECH = Path(r"C:\Users\user\AppData\Local\Temp\opencode\media-gateway-fixtures\speech.wav")
LOG = Path(r"C:\Users\user\AppData\Local\Temp\opencode\windows-router-fallback.log")
env = os.environ.copy()
env.update({
    "OMNI_HOST": "127.0.0.1", "OMNI_PORT": "9099", "OMNI_TIMEOUT": "2",
    "NANO_HOST": "192.168.8.40", "NANO_PORT": "8747",
    "FALLBACK_HOST": "192.168.8.40", "FALLBACK_PORT": "8780",
    "ROUTER_HOST": "127.0.0.1", "ROUTER_PORT": "8782",
})
with LOG.open("wb") as output:
    process = subprocess.Popen([PYTHON, str(ROOT / "omni_router.py")], cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                with urllib.request.urlopen("http://127.0.0.1:8782/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("fallback router did not start")
        part = {"type": "input_audio", "input_audio": {"data": base64.b64encode(SPEECH.read_bytes()).decode(), "format": "wav"}}
        payload = {"model": "nemochonk-nano-95b-a7b-preview-ablit", "messages": [{"role": "user", "content": [{"type": "text", "text": "Transcribe the attached speech audio."}, part]}], "stream": False, "temperature": 0, "max_tokens": 512}
        request = urllib.request.Request("http://127.0.0.1:8782/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            body = json.loads(response.read())
            status = response.status
        text = body["choices"][0]["message"]["content"]
        print("STATUS", status, "FELLOW", "fellow americans" in text.lower(), "TEXT", text[:500])
        if status != 200 or "fellow americans" not in text.lower():
            raise SystemExit(1)
        print("ROUTER_FALLBACK_PASS")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
