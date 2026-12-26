from pathlib import Path
import shutil

path = Path(r"C:\Users\user\.config\opencode\opencode.jsonc")
backup = Path(r"C:\Users\user\.config\opencode\opencode.jsonc.backup-before-omni-router-20261226")
if not backup.exists():
    shutil.copy2(path, backup)
text = path.read_text(encoding="utf-8")
marker = '"crucible-media": {'
start = text.index(marker)
end = text.index('\n    }\n  },\n  "agents"', start) + len('\n    }')
block = text[start:end]
old = '"baseURL": "http://192.168.8.40:8780/v1beta"'
new = '"baseURL": "http://127.0.0.1:8781/v1beta"'
if old not in block:
    raise SystemExit("crucible-media baseURL not found")
block = block.replace(old, new, 1)
path.write_text(text[:start] + block + text[end:], encoding="utf-8")
print("UPDATED", path)
print("BACKUP", backup)
