# Ai Senses

Public source bundle for the Crucible media gateway and Omni router.

Repository: https://github.com/fhody125-web/Ai-Senses

## Contents

- `gateway/`: media gateway, service script, unit tests, and small request fixtures.
- `router/`: Omni router, box service scripts, router tests, and integration tests.
- `windows/`: Windows router/gateway copies and PowerShell service launchers.
- `verification/`: Windows, fallback, structured-output, and OpenChamber probe scripts.
- `tools/`: configuration and documentation maintenance scripts.
- `docs/`: project notes, harness contract, quality notes, and claims ledger.
- `config/`: sanitized OpenCode provider example; the active config is not duplicated.

## Architecture

The router accepts text, inline media, OpenChamber path notes, and HTTP/video URL references. It sends media to the small Omni sidecar for descriptions, uses the existing gateway packet analysis for authoritative scene/audio metadata, and asks Nano for the final answer. The existing gateway remains the fallback.

## Run

Box services use `router/omni_server.sh`, `router/omni_router.sh`, and `gateway/gateway.sh` with the paths and environment expected by those scripts. Windows launchers are `windows/omni_server_windows.ps1` and `windows/omni_router_windows.ps1`; run them with PowerShell execution-policy bypass if required.

## Verification

The verification scripts expect the original local models, media fixtures, Nano, Omni, and gateway services. They are integration checks, not a self-contained CI suite. Small fixtures are included under `gateway/tests/`; large media and model weights are not included.

## Exclusions and limitations

Caches, logs, backups, virtualenvs, PID files, large media, model weights, and secrets are excluded. The small Omni model can still approximate details when scene detection or exact audio analysis is unavailable. See `docs/` for the full verification history and limitations.
