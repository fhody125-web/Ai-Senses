# Ai Senses

Ai Senses is a general-purpose toolkit for giving AI systems useful context from audio and video.

Repository: https://github.com/fhody125-web/Ai-Senses

## Overview

Ai Senses provides media preprocessing, proxying, routing, caching, service launchers, and verification tools. It is designed to work with different models and harnesses. Crucible, Nano, Omni, and OpenChamber are implementation examples, not limitations of the project.

## Vision and audio capabilities

The pipeline gives a vision model the ability to process video and sound. Video is converted into timestamped frames using adaptive sampling and scene-change detection, while audio is converted into transcripts and sound labels using AST, with YAMNet as a fallback. The default pipeline samples up to 32 frames at 4 fps and 1280px width. Video inputs are normalized before local inference, and media answers disable tools so replies stay direct. When earlier media exists in a chat, the model receives `view_media` and `omni_media` tools: `view_media` returns selected frames (optionally at a requested timestamp) for the model to inspect visually itself, while `omni_media` requests a fresh Omni analysis for motion, timing, or sound/audio questions. Unrelated turns stay direct and keep their normal tools.

The router can also load local path notes and HTTP/video URL references, combine media-model descriptions with deterministic scene and audio analysis, and produce a final answer through another model.

## Repository contents

- `gateway/`: media preprocessing and an OpenAI-compatible proxy, with unit tests and small fixtures.
- `router/`: media-reference routing, sidecar integration, and integration tests.
- `windows/`: Windows source copies and PowerShell service launchers.
- `verification/`: fallback, structured-output, and OpenChamber probe scripts.
- `tools/`: configuration and documentation maintenance scripts.
- `config/`: a sanitized, harness-neutral provider example.

## Architecture

A harness sends text or media to the gateway. The gateway converts audio and video into text and images that a model can use. The router can additionally resolve media references in prompts, retrieve large files or HTTP/video URLs, and combine a small media model's description with deterministic scene and audio analysis before requesting a final answer.

The same building blocks can be used with different models and harnesses. No particular model or chat application defines the project.

## Running the services

The box scripts are `router/omni_server.sh`, `router/omni_router.sh`, and `gateway/gateway.sh`. The Windows launchers are `windows/omni_server_windows.ps1` and `windows/omni_router_windows.ps1`; use PowerShell execution-policy bypass if required.

Paths, models, and service addresses are configuration details and can be adapted to your environment.

## Verification

The verification scripts expect the original local models, media fixtures, and services. They are integration checks rather than a self-contained CI suite. Small fixtures are included under `gateway/tests/`; large media and model weights are not included.

## Scope and limitations

Caches, logs, backups, virtualenvs, PID files, large media, model weights, and secrets are excluded. Small models can still approximate details when scene detection or exact audio analysis is unavailable.
