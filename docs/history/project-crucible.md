# Crucible Media Gateway

Local OpenAI-compatible proxy at `http://192.168.8.40:8780/v1`, backed by Crucible 0.58.0 on `192.168.8.40:8747/v1`.

Scope: audio/video attachment preprocessing on the box, transparent chat proxying, cache, launcher, tests, and a new OpenCode provider after tests pass.

Hard constraints: never set `CRUCIBLE_EXACT=1`; do not modify, stop, or restart Crucible/Nano; do not touch Ciru, Halogen, or Gufo; CPU only; no NPU; total media-model memory target under ~2 GB; no cloud inference.
