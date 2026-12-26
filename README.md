# Ai Senses

Ai Senses is a collection of tools for giving AI systems better context from audio and video.

I built it because handing a model a media file is not always enough. The useful part is turning that file into something the model can reason about: timestamped frames, transcripts, sound labels, and descriptions it can trust.

The repo contains the middleware, router, service launchers, tests, and notes from that work. Crucible, Nano, Omni, and OpenChamber were part of the development path, but they are examples—not the limits of the project.

Repository: https://github.com/fhody125-web/Ai-Senses

## What is here

- `gateway/`: media preprocessing and an OpenAI-compatible proxy, with unit tests and small fixtures.
- `router/`: media-reference routing, sidecar integration, and integration tests.
- `windows/`: Windows copies and PowerShell service launchers.
- `verification/`: fallback, structured-output, and OpenChamber probe scripts.
- `tools/`: configuration and documentation maintenance scripts.
- `docs/`: the working guide and supporting project notes. Older implementation notes are kept under `docs/history/`.
- `config/`: a sanitized provider example; the active config is not duplicated.

## How the pieces fit

A harness sends text or media to the gateway. The gateway turns audio and video into text and images that a model can use. The router can also find media references in prompts, load large files or HTTP/video URLs, and combine a small media model's description with deterministic scene and audio analysis before asking another model for the final answer.

The same building blocks can be used with different models and harnesses. No particular model or chat application defines the project.

## Running it

The box scripts are `router/omni_server.sh`, `router/omni_router.sh`, and `gateway/gateway.sh`. The Windows launchers are `windows/omni_server_windows.ps1` and `windows/omni_router_windows.ps1`; use PowerShell execution-policy bypass if your system requires it.

Paths, models, and service addresses are configuration details. Change them for your own setup rather than treating the examples as fixed requirements.

## Verification

The verification scripts expect the original local models, media fixtures, and services. They are integration checks, not a self-contained CI suite. Small fixtures are included under `gateway/tests/`; large media and model weights are not included.

## Exclusions and limitations

Caches, logs, backups, virtualenvs, PID files, large media, model weights, and secrets are excluded. Small models can still approximate details when scene detection or exact audio analysis is unavailable. See `docs/` for the working guide and `docs/history/` for the original implementation notes.
