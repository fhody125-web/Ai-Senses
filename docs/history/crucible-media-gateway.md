# Crucible Media Gateway

Local CPU-only OpenAI-compatible proxy between OpenCode and Crucible.

- Gateway: `http://192.168.8.40:8780/v1`
- Crucible: `http://192.168.8.40:8747/v1` (unchanged)
- Health: `http://192.168.8.40:8780/health`

## Run

```bash
cd /home/fahad/crucible-media-gateway
./gateway.sh start
./gateway.sh status
./gateway.sh stop
```

The launcher manages only this gateway PID. It does not start, stop, or restart Crucible, Nano, Ciru, Halogen, or Gufo. `CRUCIBLE_EXACT` is never set by the gateway.

## Media behavior

OpenCode/AI SDK audio parts use `input_audio` with base64 `data` and `format`; video parts use `video_url` with a data URL. The gateway also accepts `audio_url`, `video_url`, `file`/`input_file` data URLs, and common audio/video part variants. Image-only and text-only requests are forwarded without media processing.

Audio is decoded by ffmpeg to 16 kHz mono WAV, segmented by Silero VAD ONNX, transcribed by faster-whisper CPU int8 (default `small`), and non-speech is labeled by YAMNet ONNX AudioSet scores. Video uses ffprobe/ffmpeg to sample up to six timestamped JPEG frames (default maximum width 1024, JPEG qscale 4) and runs the same audio pipeline on its audio track. Frames are sent as `image_url` data URLs with timestamp text. Set `VIDEO_CONTACT_SHEET=1` to use a labeled contact sheet instead.

The rewritten request contains explicit text such as `[Audio transcript, mm:ss]`, `[Audio description]`, and `[Video sampling]`. Nano receives text and images, not native audio or video understanding.

## Limits and configuration

Defaults can be overridden with environment variables before `./gateway.sh start`:

- `MAX_REQUEST_BYTES=134217728`
- `MAX_MEDIA_BYTES=67108864`
- `MAX_AUDIO_SECONDS=300`
- `MAX_VIDEO_SECONDS=120`
- `VIDEO_FRAMES=6`, `VIDEO_WIDTH=1024`
- `WHISPER_MODEL=small`
- `CACHE_MAX_ENTRIES=32`, `CACHE_MAX_AGE_DAYS=7`
- `STAGE_TIMEOUT=120`, `UPSTREAM_TIMEOUT=600`, `KEEPALIVE_SECONDS=5`

Media is SHA-256 hashed. Results and frames are cached under `cache/`; oldest entries are removed when the configured count/age limits are exceeded. Logs are JSON lines in `logs/gateway.log`. Streaming responses use chunked SSE. Keepalive comments are emitted only during media preprocessing; upstream SSE is forwarded without injected comments so partial JSON lines cannot be corrupted.

## Tests

Local fixtures are in `tests/fixtures/`: `speech.wav`, `non_speech.wav`, and `short_video.mp4`.

Required integration coverage: text-only normal/streaming/tools parity, speech transcript, non-speech sound description, and short video with sound. Results and exact commands are recorded in `progress.md` and `CLAIMS.md`.

## OpenCode

After tests pass, back up `C:\Users\user\.config\opencode\opencode.jsonc` and add a separate `crucible-media` provider pointing to `http://192.168.8.40:8780/v1`, copying the existing `crucible` Nano model entries. Keep `crucible` unchanged as fallback, validate JSONC, and reload/restart OpenCode.

## Verified on 2026-12-25

- Live AI SDK capture confirmed `input_audio` (`data` + `format`) and `video_url` (data URL). Capture: `C:/Users/user/AppData/Local/Temp/opencode/media-gateway-probe/capture.json`.
- `GET /v1/models`: direct and gateway JSON were exactly equal.
- Text parity: both returned `PARITY_OK`; streaming both returned `STREAM_OK` and `[DONE]`; tools both returned `get_status` with `{}` arguments.
- Image-only direct/gateway answer content matched exactly.
- Speech tests from both box and Windows reached Nano with the JFK transcript; Nano repeated the sentence.
- Non-speech tests from both box and Windows produced YAMNet labels (`Sine wave`, `Silence`, `Synthesizer`) and Nano descriptions.
- Short video tests from both box and Windows sent six JPEG frames plus audio labels; Crucible accepted multiple images and Nano described the frames and telephone/busy/dial-tone audio. The Windows final run finished with `stop`; the box run produced a substantive answer with `length` at the 512-token test cap.
- Uncached streaming speech emitted `: keepalive` before SSE chunks and ended with `[DONE]`.
- Over-limit 121 s video returned HTTP 413 with `video_too_long` and a readable message.
- Unit/payload/LRU tests: `UNIT_TESTS_PASS`; final integration assertion sweep: `INTEGRATION_ASSERTIONS_PASS` (14 checks).
- A fresh uncached speech request against the final gateway process also passed. Final gateway RSS with Whisper, Silero VAD, and YAMNet loaded: 650,364 KB (about 635 MiB), below the ~2 GB target. Crucible PID remained 1504483 and its environment had no `CRUCIBLE_EXACT` setting.
- Box firewall rule added for the requested Windows access: `ufw allow 8780/tcp`.

## OpenCode integration completed

Backup: `C:\Users\user\.config\opencode\opencode.jsonc.backup-before-crucible-media-20261225`.

The new `crucible-media` provider points to `http://192.168.8.40:8780/v1` and copies all four Nano model entries. Its advertised inputs include `audio` and `video` so OpenCode can attach media; model IDs, names, limits, variants, and tool settings are preserved. The old `crucible` provider is unchanged. JSONC validation passed. Reload or restart OpenCode to use the new provider.

## OpenCode SSE compatibility fix

OpenCode reported `Invalid crucible-media/chat-completions stream event` during a video attempt. The gateway log also showed an `input_video` attachment taking the raw passthrough path. The gateway now:

- Recognizes OpenCode's `input_video` / `video_url` attachment shape.
- Emits keepalive comments only while preprocessing media, never while forwarding upstream SSE bytes.

Verification: `UNIT_TESTS_PASS`; an `input_video` request reached Nano with frames and audio; a long uncached stream produced two preprocessing keepalives and `invalidJson: []`; ordinary text streaming produced `TEXT_STREAM_FIX_PASS` with no keepalive comments. Only the gateway was restarted. Retry the video attachment in OpenCode.

## Harness-agnostic Omni middleware verification (2026-12-26)

- [x] Requirement recorded: the gateway sits between the engine and any harness and gives the model native-like ability to handle videos and sound without an OpenCode plugin.
- [x] Independent AI SDK harness passed speech, non-speech, and short video through the gateway: `HARNESS_AI_SDK_PASS`. Results: `C:/Users/user/AppData/Local/Temp/opencode/harness-ai-sdk-media-results.json`.
- [x] Raw HTTP harness had already passed text/tools/streaming parity and all three media cases.
- [x] Harness-neutral contract documented in `/home/fahad/crucible-media-gateway/HARNESS.md`.
- [ ] OpenCode 2.1.1 native prompt attachments remain a separate client-side blocker; media-capable harnesses and explicit gateway calls use the verified middleware contract.

## Standard OpenCode Omni reference and adapter verification (2026-12-26)

- [x] Standard reference inspected: OpenCode's real Omni catalog uses `attachment: true` and `modalities.input`; its AI SDK path emits `input_audio` and `video_url` media parts. The OpenCode 2.1.1 CLI prompt MIME detector only recognizes images, PDF, and text, so raw WAV/MP4 prompt attachments become `application/octet-stream` even for a real Omni model.
- [x] Standard AI SDK media path passed speech, non-speech, and short video through the proxy: `HARNESS_AI_SDK_PASS`. Results: `C:/Users/user/AppData/Local/Temp/opencode/harness-ai-sdk-media-results.json`.
- [x] Proxy packet endpoint passed speech and video: `OMNI_PACKET_PASS`; speech returned transcript text and video returned six JPEG frames plus audio labels. Results: `C:/Users/user/AppData/Local/Temp/opencode/omni-packet-results.json`.
- [x] Native OpenCode `/omni` command passed the complete adapter flow for video (`ses_d50aaf79cffeOxylN8Ph3tDqL1`) and speech (`ses_d50a89a46ffefnes4bdEooe3fd`): the command generated the packet, OpenCode read the supported text/images, and Nano returned an Omni-like description. No plugin was created or re-enabled.
- [x] Gateway unit tests passed after the adapter change: `UNIT_TESTS_PASS`. Only the media gateway was restarted (PID 1531475); Crucible/Nano remained on PID 1525916 and `CRUCIBLE_EXACT=1` was absent.
- [ ] OpenCode 2.1.1 raw prompt attachments remain a client-side limitation. The standard AI SDK media path and the thin `/omni` adapter are the verified ways to deliver Omni-like audio/video handling without changing Crucible/Nano.

## Native OpenCode/OpenChamber Omni path via Gemini generate-content (2026-12-26)

- [x] Gateway now exposes `POST /v1beta/models/{model}:streamGenerateContent` (SSE) and `POST /v1beta/models/{model}:generateContent`, translating Gemini `contents`, `systemInstruction`, `tools[].functionDeclarations`, `toolConfig`, and `generationConfig` plus `inlineData` audio/video/image parts into Crucible `/v1/chat/completions`, and translating text, reasoning, tool calls, finish reasons, and usage back to Gemini responses.
- [x] Direct gateway verification passed (`GEMINI_GATEWAY_PASS`): text (`GEMINI_TEXT_OK`), speech `inlineData` (JFK transcript, `finish=STOP`), video `inlineData` (six frames + telephone/busy/dial-tone labels, `finish=STOP`), and tool call (`get_status`). Results: `C:/Users/user/AppData/Local/Temp/opencode/gemini-gateway-results.json`.
- [x] Global config switched only `crucible-media` from `@opencode/ai/providers/openai-compatible` at `/v1` to `@opencode/ai/providers/google` at `http://192.168.8.40:8780/v1beta` with a local `apiKey`; all four Nano models and every other provider are unchanged. Backup: `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-native-omni-gemini-20261226` (SHA-256 `3efdf12ed97acb0db6660669c3524ba6678201ed459f4db75454fe8c11d35673`; current SHA-256 `ad88395b3844edc24664e533d27eb197515714951aa8e40be6f0e869ba04287e`). JSONC validation passed; diff is limited to the provider package, baseURL, and apiKey lines.
- [x] Native OpenChamber OpenCode engine 2.6.6 (identical copied server bundle) with the global config passed end-to-end through the gateway: text `ses_d507e5a25ffeXGWfu7pDGet5dN` (`NATIVE_GLOBAL_TEXT_OK`), audio `ses_d507df122ffexu9FJF5hljbbJA` (JFK transcript from `audio/wav` `inlineData`), video `ses_d507d92edffeLPDvVWDCU3fMId` (color bars + telephone labels from `video/mp4` `inlineData`), and tool loop `ses_d507d03dbffen0MOQe1wg30k7W` (shell tool completed, `NATIVE_GLOBAL_TOOL_OK`).
- [x] Uncached 30-second audio through the same native path triggered 11.154s gateway preprocessing and SSE keepalives; OpenChamber completed with the transcript (`ses_d507744ffffeJIMTaG3iTGal4U`), confirming Gemini SSE comment keepalives are tolerated.
- [x] Active OpenChamber server (PID 10928) picked up the new config without a restart; fresh active-server sessions returned `ACTIVE_OPENCHAMBER_TEXT_OK` (`ses_d50797d38ffeaLWEmX5RPqk0s4`) and `ACTIVE_OK` (`ses_d507912f7ffeCZR30BijKcYD3L`) through the Gemini endpoint (gateway request IDs `83cbd7212c60` and `9f9799a01fd1`).
- [x] OpenCode Desktop CLI 2.1.1 still passes text and tool loops through the new Gemini endpoint (`CLI_TEXT_OK`, `CLI_TOOL_OK`), but its older attachment MIME detector and `read` tool reject raw WAV/MP4 files (`application/octet-stream`); the native media path is verified on OpenChamber's bundled OpenCode engine 2.6.6.
- [x] Regression: gateway `UNIT_TESTS_PASS` (including Gemini mapping tests) and the AI SDK OpenAI-chat media harness still `HARNESS_AI_SDK_PASS` for speech, non-speech, and video.
- [x] Safety: only the media gateway was restarted (PID 1532766); Crucible/Nano remained on PID 1525916; `CRUCIBLE_EXACT=1` was absent; no OpenCode plugin was created or re-enabled; Ciru/Halogen/Gufo were untouched.

## Gateway upgrade: adaptive media sampling and richer audio features (2026-12-26)

- [x] Video sampling is now adaptive: `VIDEO_FPS=2`, `VIDEO_MAX_FRAMES=16` (legacy `VIDEO_FRAMES` still caps the maximum), `MIN_VIDEO_FRAMES=4`, scene-change detection with `VIDEO_SCENE_THRESHOLD=0.30` and `VIDEO_SCENE_MAX=6`, exact fractional timestamps, safe end-of-video fallback, and parallel frame extraction with `VIDEO_PARALLEL=4`.
- [x] Audio output now includes word timestamps (`AUDIO_WORDS_MAX=200`), language and word-count metadata, RMS/peak/ZCR/pitch features with configurable gating (`AUDIO_PITCH_MIN_RMS=0.02`, `AUDIO_PITCH_MIN_CONFIDENCE=0.35`), a precise audio timeline, and compact metadata parts while preserving the existing transcript and sound-label fields.
- [x] Cache version is `v4` and cache keys include all sampling/audio feature configuration, so old six-frame results are not reused.
- [x] Verification passed: `UNIT_TESTS_PASS`; direct text/streaming/tools parity (`PARITY_OK`, `STREAM_OK`, tool calls); `HARNESS_AI_SDK_PASS`; and `EVAL_PASS` for speech, speech-plus-music, scene-change video, short video, and long scene-change video. Results: `C:/Users/user/AppData/Local/Temp/opencode/gateway-improvement-eval.json`.
- [x] Measured improvements: `short_video.mp4` now produces 9 frames instead of 6; the 6s scene-change fixture produces 13 frames with scene changes at `00:02.00` and `00:04.00`; the 20s fixture is capped at 16 frames with scene changes at `00:05.00`, `00:10.00`, and `00:15.00`. Measured packet latency was 62–500ms depending on cache state, and Nano answers included RMS, ZCR, pitch, and precise scene timestamps.
- [x] Native OpenChamber E2E passed through the upgraded gateway: audio session `ses_d5045c5caffe74jsJMGuAXc3ln`; video session `ses_d50452ffcffeyR87VBAdrKqB4E` described red→blue at `00:02.00` and blue→green at `00:04.00` using 13 adaptive frames plus audio RMS/ZCR features.
- [x] Safety: only the media gateway was restarted (final PID `1539439`); Crucible/Nano remained on PID `1525916`; `CRUCIBLE_EXACT=1` was absent; no OpenCode plugin or other service was changed.
- Limitations remain explicit: inputs are derived transcript/labels/sampled frames, not native audio/video tensors; video duration is capped at 120s and frames at 16 by default; scene detection is configurable and can be disabled with `VIDEO_SCENE_MAX=0`.

## Omni proxy router with small Omni sidecar (2026-12-26)

- [x] Selected `LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M` (2.17B parameters, 1.02GiB model) with ROCm llama.cpp b11960. Box has AMD Radeon 8060S gfx1151 with 44.5GiB free GPU memory at benchmark time, PyTorch 2.10 ROCm, and Transformers 5.24.1.
- [x] Benchmarked speech, speech-plus-music, scene-change video, short video, and long scene-change video. Speech transcript was correct at 87.3 t/s; HTTP audio completed with 278ms prompt and 296ms generation; HTTP video produced valid JSON at 86.5 t/s with 1.39s prompt and 2.46s generation. Model offloaded 25/25 layers to GPU; mmproj estimated 851MiB.
- [x] Implemented `omni_router.py`, `omni_router.sh`, `omni_server.sh`, and `tests_router.py`. Router provides text fast path to Nano, Omni HTTP media descriptions with structured JSON and cache, Nano final answers, and fallback to the existing gateway on Omni errors. Router listens on 8781; Omni server on 8081; Nano on 8747; fallback gateway on 8780.
- [x] Verification passed: `ROUTER_UNIT_TESTS_PASS`, `ROUTER_INTEGRATION_PASS`, and `ROUTER_FALLBACK_PASS`. Native OpenChamber E2E through the router via SSH tunnel passed audio session `ses_d4e585fd2ffeGWo9PBxLudIO6J` and video session `ses_d4e577cb0ffeM46OD14tgFn5Of`.
- [x] Real-media A/B evaluation completed all five cases with `AB_EVAL_PASS`; results are in `C:/Users/user/AppData/Local/Temp/opencode/omni-router-ab-results.json` (box copy: `/home/fahad/omni-benchmark/omni-router-ab-results.json`). Router marker pass was 3/5 and gateway marker pass was 5/5; gateway was stronger on `scene_changes` and `short_video`, so the initial live OpenChamber config remained on the gateway pending further tuning; the later path/URL verification switched it to the router.
- [x] Services: Omni server is supervised by `omni_server.sh` on PID `1557534`; router is supervised by `omni_router.sh` on PID `1556727`. Crucible/Nano remained on PID `1525916`; `CRUCIBLE_EXACT=1` was absent; no OpenCode plugin or other live service was changed. Public Windows access to port 8781 used an SSH tunnel because the ufw rule requires sudo; no firewall change was made.
- Limitations: the small Omni model can misestimate scene timestamps and sound labels. A/B results show the gateway is stronger on some fixtures, so the router was initially opt-in; the later verified path/URL rollout makes it the active provider with the gateway retained as fallback.

## Path-note and HTTP/video URL router verification (2026-12-26)

- [x] Added OpenChamber path-note and HTTP/video URL reference extraction/loading to `omni_router.py` for chat and Gemini payloads, including native Gemini text parts without a `type` field; added reference size checks and FFmpeg compression for large audio/video before the Omni sidecar.
- [x] Fixed duplicate system-message handling and removed tool declarations from media-description requests so Nano returns a final answer instead of starting another tool loop.
- [x] `ROUTER_UNIT_TESTS_PASS` passed on Windows and the box. `WINDOWS_ROUTER_REFERENCES_PASS` passed four real cases (the 273,908,188-byte MKV and MDN `flower.mp4`) through chat and Gemini; `ROUTER_INTEGRATION_PASS` and `BOX_ROUTER_REFERENCES_PASS` passed on the box.
- [x] `ROUTER_FALLBACK_PASS` passed with Omni deliberately unavailable on port 9099; the existing gateway returned the expected speech transcript.
- [x] Final native OpenChamber E2E passed large-MKV session `ses_d4dc55968ffe0NtliesSJyZ1u2` and URL session `ses_d4dc4d599ffejgfiNnQSaTTLLi`, both with `TOOLS []`.
- [x] `crucible-media` now uses `http://127.0.0.1:8781/v1beta`. Pre-switch backup: `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-omni-router-20261226`; final backup: `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-omni-router-verified-20261226`. JSONC validation passed and the diff is only the baseURL line; the gateway at port 8780 remains the fallback.
- [x] Final services: Windows router PID 26720 and Omni PID 18012; box router PID 1564220 and Omni PID 1561137. Gateway PID 1539439 and Crucible/Nano PID 1525916 remained unchanged; `CRUCIBLE_EXACT=1` was absent. No OpenCode plugin, Ciru, Halogen, or Gufo changes were made.
- Limitations: the earlier five-case A/B had router marker pass 3/5 versus gateway 5/5, and the small Omni model can misestimate timestamps and sound labels. The router is active for the verified path/URL rollout, not because it won that A/B.

## Gateway analysis precision augmentation (2026-12-26 follow-up)

- [x] Reused the existing gateway `/v1/omni/packet` analysis for audio/video after router compression. The router extracts its text parts, adds them to the Omni prompt, and appends them to the description sent to Nano as authoritative evidence.
- [x] Nano is instructed to use only timestamps and sound labels explicitly present in the supplied analysis and not invent missing values.
- [x] `ROUTER_UNIT_TESTS_PASS`, `ROUTER_INTEGRATION_PASS`, `WINDOWS_ROUTER_REFERENCES_PASS`, and `ROUTER_FALLBACK_PASS` passed after the change.
- [x] Native OpenChamber scene fixture session `ses_d4d24f804ffeF1JONah5Xc8PTn` returned exact `00:02.00` and `00:04.00` scene changes plus `Silence`, `Dial tone`, and `Telephone` labels with RMS/ZCR measurements; native URL session `ses_d4d23cea5ffeekh6NDJyUqYrN3` also passed with `TOOLS []`.
- [x] Final follow-up services: Windows router PID 26720 and Omni PID 18012; box router PID 1564220 and Omni PID 1561137. Gateway PID 1539439 and Crucible/Nano PID 1525916 remained unchanged; temporary probe server and tunnels were stopped.
- Remaining limitation: gateway scene detection can miss changes in continuous gameplay, and Omni/Nano can still approximate visual or audio details when no exact analysis is available. This is a precision improvement, not a larger-model replacement.

## Public Ai Senses repository (2026-12-26)

- [x] Created public GitHub repository `fhody125-web/Ai-Senses` at https://github.com/fhody125-web/Ai-Senses with description `Ai Senses - media gateway and Omni router code`.
- [x] Pushed `main` commit `609825741d93484b1983d9c5ee62ee20db46d726`: 41 files containing the gateway, router, Windows launchers, verification scripts, tools, small test fixtures, and documentation. GitHub visibility was verified as `PUBLIC`.
- [x] Bundle exclusions: caches, logs, backups, virtualenvs, PID files, large media, model weights, and secrets. The active OpenCode config was not duplicated; a sanitized provider example is included.
- [x] Linked the OpenChamber session to the repository and recorded the repo in project memory.
