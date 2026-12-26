# Ai Senses

This folder contains the working notes for Ai Senses, a general media-understanding toolkit.

## The project

Ai Senses is about making audio and video useful to AI systems. It includes local preprocessing, proxying, routing, caching, service launchers, tests, and verification notes.

The project is not tied to one model or one chat application. Crucible, Nano, Omni, and OpenChamber appear in the notes because they were used while building and testing the tools; other models and harnesses can use the same contracts.

## Code map

- `gateway/`: media preprocessing and proxy code.
- `router/`: media-reference routing and sidecar integration.
- `windows/`: Windows launchers and source copies.
- `verification/`: repeatable probe and fallback scripts.
- `tools/`: configuration and documentation helpers.

## Implementation history

The detailed notes in this folder record the original implementation and its verification. They are kept as evidence and as a starting point for further work, not as a statement that Ai Senses is limited to those tools.

The original gateway and project overviews are preserved in:

- `history/crucible-media-gateway.md`
- `history/project-crucible.md`

## Verification

The scripts in `verification/` and the test files beside the source are integration checks. They expect the original local models, media fixtures, and services. Small fixtures are included; large media and model weights are not.

Known limitations are recorded alongside the notes. In particular, scene detection can miss changes in continuous media, and small models can still approximate visual or audio details when exact analysis is unavailable.

## Public Ai Senses repository

- Repository: https://github.com/fhody125-web/Ai-Senses
- The current `main` branch contains the source bundle and documentation.
- The project is general; these notes document specific implementations and verification runs.
