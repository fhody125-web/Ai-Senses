from pathlib import Path

marker = "## Path-note and HTTP/video URL router verification (2026-12-26)"
section = """## Path-note and HTTP/video URL router verification (2026-12-26)

- [x] Added OpenChamber path-note and HTTP/video URL reference extraction/loading to `omni_router.py` for chat and Gemini payloads, including native Gemini text parts without a `type` field; added reference size checks and FFmpeg compression for large audio/video before the Omni sidecar.
- [x] Fixed duplicate system-message handling and removed tool declarations from media-description requests so Nano returns a final answer instead of starting another tool loop.
- [x] `ROUTER_UNIT_TESTS_PASS` passed on Windows and the box. `WINDOWS_ROUTER_REFERENCES_PASS` passed four real cases (the 273,908,188-byte MKV and MDN `flower.mp4`) through chat and Gemini; `ROUTER_INTEGRATION_PASS` and `BOX_ROUTER_REFERENCES_PASS` passed on the box.
- [x] `ROUTER_FALLBACK_PASS` passed with Omni deliberately unavailable on port 9099; the existing gateway returned the expected speech transcript.
- [x] Final native OpenChamber E2E passed large-MKV session `ses_d4dc55968ffe0NtliesSJyZ1u2` and URL session `ses_d4dc4d599ffejgfiNnQSaTTLLi`, both with `TOOLS []`.
- [x] `crucible-media` now uses `http://127.0.0.1:8781/v1beta`. Pre-switch backup: `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-omni-router-20261226`; final backup: `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-omni-router-verified-20261226`. JSONC validation passed and the diff is only the baseURL line; the gateway at port 8780 remains the fallback.
- [x] Final services: Windows router PID 46948 and Omni PID 18012; box router PID 1561511 and Omni PID 1561137. Gateway PID 1539439 and Crucible/Nano PID 1525916 remained unchanged; `CRUCIBLE_EXACT=1` was absent. No OpenCode plugin, Ciru, Halogen, or Gufo changes were made.
- Limitations: the earlier five-case A/B had router marker pass 3/5 versus gateway 5/5, and the small Omni model can misestimate timestamps and sound labels. The router is active for the verified path/URL rollout, not because it won that A/B.
"""
old_a = "so the live OpenChamber config remains on the gateway pending further tuning."
new_a = "so the initial live OpenChamber config remained on the gateway pending further tuning; the later path/URL verification switched it to the router."
old_b = "so the router is an opt-in proxy rather than a default replacement."
new_b = "so the router was initially opt-in; the later verified path/URL rollout makes it the active provider with the gateway retained as fallback."
paths = [
    Path("/home/fahad/crucible-media-gateway/README.md"),
    Path("/home/fahad/crucible-media-gateway/progress.md"),
    Path("/home/fahad/crucible-media-gateway/claims.md"),
    Path("/home/fahad/crucible-media-gateway/plan.md"),
    Path("/home/fahad/crucible-media-gateway/HARNESS.md"),
    Path("/home/fahad/crucible/.crucible/QUALITY_NOTES.md"),
]
for path in paths:
    text = path.read_text(encoding="utf-8")
    text = text.replace(old_a, new_a).replace(old_b, new_b)
    if marker not in text:
        text += "\n" + section
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print("UPDATED", path)
