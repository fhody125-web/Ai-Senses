from pathlib import Path

marker = "## Gateway analysis precision augmentation (2026-12-26 follow-up)"
section = """## Gateway analysis precision augmentation (2026-12-26 follow-up)

- [x] Reused the existing gateway `/v1/omni/packet` analysis for audio/video after router compression. The router extracts its text parts, adds them to the Omni prompt, and appends them to the description sent to Nano as authoritative evidence.
- [x] Nano is instructed to use only timestamps and sound labels explicitly present in the supplied analysis and not invent missing values.
- [x] `ROUTER_UNIT_TESTS_PASS`, `ROUTER_INTEGRATION_PASS`, `WINDOWS_ROUTER_REFERENCES_PASS`, and `ROUTER_FALLBACK_PASS` passed after the change.
- [x] Native OpenChamber scene fixture session `ses_d4d24f804ffeF1JONah5Xc8PTn` returned exact `00:02.00` and `00:04.00` scene changes plus `Silence`, `Dial tone`, and `Telephone` labels with RMS/ZCR measurements; native URL session `ses_d4d23cea5ffeekh6NDJyUqYrN3` also passed with `TOOLS []`.
- [x] Final follow-up services: Windows router PID 26720 and Omni PID 18012; box router PID 1564220 and Omni PID 1561137. Gateway PID 1539439 and Crucible/Nano PID 1525916 remained unchanged; temporary probe server and tunnels were stopped.
- Remaining limitation: gateway scene detection can miss changes in continuous gameplay, and Omni/Nano can still approximate visual or audio details when no exact analysis is available. This is a precision improvement, not a larger-model replacement.
"""
old_windows = "Windows router PID 46948 and Omni PID 18012; box router PID 1561511 and Omni PID 1561137."
new_windows = "Windows router PID 26720 and Omni PID 18012; box router PID 1564220 and Omni PID 1561137."
paths = [
    Path("/home/fahad/crucible-media-gateway/README.md"),
    Path("/home/fahad/crucible-media-gateway/progress.md"),
    Path("/home/fahad/crucible-media-gateway/claims.md"),
    Path("/home/fahad/crucible-media-gateway/plan.md"),
    Path("/home/fahad/crucible-media-gateway/HARNESS.md"),
    Path("/home/fahad/crucible/.crucible/QUALITY_NOTES.md"),
]
for path in paths:
    text = path.read_text(encoding="utf-8").replace(old_windows, new_windows)
    if marker not in text:
        text += "\n" + section
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print("UPDATED", path)
