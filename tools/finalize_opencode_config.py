from pathlib import Path
import difflib
import hashlib
import json
import shutil

path = Path(r"C:\Users\user\.config\opencode\opencode.jsonc")
pre_switch = Path(r"C:\Users\user\.config\opencode\opencode.jsonc.backup-before-omni-router-20261226")
backup = Path(r"C:\Users\user\.config\opencode\opencode.jsonc.backup-before-omni-router-verified-20261226")
result_path = Path(r"C:\Users\user\AppData\Local\Temp\opencode\opencode-router-config-verification.json")
if not pre_switch.is_file():
    raise SystemExit(f"missing pre-switch backup: {pre_switch}")
if not backup.exists():
    shutil.copy2(path, backup)
text = path.read_text(encoding="utf-8")
pre_text = pre_switch.read_text(encoding="utf-8")
required = '"baseURL": "http://127.0.0.1:8781/v1beta"'
old = '"baseURL": "http://192.168.8.40:8780/v1beta"'
assert required in text, "router baseURL is not active"
assert old in pre_text, "pre-switch backup does not contain gateway baseURL"
diff = list(difflib.unified_diff(pre_text.splitlines(), text.splitlines(), fromfile=str(pre_switch), tofile=str(path), lineterm=""))
result = {
    "active": str(path),
    "pre_switch_backup": str(pre_switch),
    "final_backup": str(backup),
    "active_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    "pre_switch_sha256": hashlib.sha256(pre_switch.read_bytes()).hexdigest(),
    "diff": diff,
}
result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
print("CONFIG_ROUTER_URL_VERIFIED", required)
print("ACTIVE_SHA256", result["active_sha256"])
print("PRE_SWITCH_SHA256", result["pre_switch_sha256"])
print("DIFF_LINES", len(diff))
for line in diff:
    print(line)
print("CONFIG_VERIFICATION_SAVED", result_path)
