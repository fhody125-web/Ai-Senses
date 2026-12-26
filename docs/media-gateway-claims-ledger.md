# Ai Senses claims ledger

Started: 2026-12-25. These notes preserve the original implementation history; the project itself is not limited to OpenChamber, Nano, or Omni. The old session `ses_d529…` was not reused or edited.

## Acceptance promises

- [x] Baseline: read gateway README/progress/claims/plan/gateway.py/gateway.sh/logs; verify PID 1519305, port 8780, health OK; run `tests_unit.py` — VERIFIED: `UNIT_TESTS_PASS`; health `status=ok`; gateway PID 1519305.
- [x] Native path: inspect current `crucible-media` config plus OpenCode 2.1.1 docs/schema; determine whether audio/video reach the gateway without a plugin — VERIFIED: native package is active, but fresh attachment tests show OpenCode drops audio/video before the gateway.
- [x] Fresh-session tests: text/tools/streaming parity; speech audio -> transcript; non-speech audio -> sound description; short video -> frames + audio description; gateway logs show real media parts; no OpenCode schema errors — VERIFIED: direct/gateway parity and all three gateway media cases pass; fresh OpenCode attachment runs confirm the native blocker; no new schema errors.
- [x] Blocker/fallback: if OpenCode drops media, document exact evidence and a clean fallback without faking success or adding a plugin — VERIFIED: OpenCode 2.1.1 persists file and data-URL media as `application/octet-stream` and sends `parts: []`/`proxy_passthrough`; fallback is explicit gateway `/v1/chat/completions` media requests or pre-converted text/JPEG attachments.
- [x] Config safety: back up `opencode.jsonc` before edits and validate JSONC after any edit — VERIFIED: `opencode.jsonc.backup-before-native-media-verification-20261226` is byte-identical; JSONC validation and old-provider comparison pass.
- [x] Documentation: update gateway `progress.md`/`claims.md` and `/home/fahad/crucible/.crucible/QUALITY_NOTES.md` — VERIFIED: appended and read back `## 2026-12-26 media gateway verification` in all three required files plus `plan.md`.
- [x] Report: concrete measured results and exact remaining blocker, with unverified items labeled — VERIFIED: results and blocker audited against command output, saved result files, gateway logs, and config hashes.

## Scope promises / do-not-touch

- [x] No OpenCode plugin created or re-enabled; disabled plugin remains moved aside — active plugin list contains built-ins and the existing goal plugin only.
- [x] Crucible/Nano not modified, stopped, or restarted — PID 1525916 verified before and after tests; no restart command issued in this session.
- [x] Ciru/Halogen/Gufo not touched — no service commands or config edits for those providers.
- [x] `CRUCIBLE_EXACT` never set to `1` — `/proc/1525916/environ` has no `CRUCIBLE_EXACT=1` match.
- [x] Old `ses_d529…` session not reused or edited — no session command targeted it in this session.
- [x] RTX 4080 not used; box remains inference + RAG only for this work — no RTX routing or installation.
- [x] No heavy jobs started while the user is on the box — only small, explicitly requested fixture/integration tests; no downloads, training, or dataset processing.

## Evidence to collect

- VERIFIED 2026-12-26: OpenCode CLI/server version `2.1.1`; shared service healthy; active config contains native `@opencode/ai/providers/openai-compatible` for `crucible-media`.
- VERIFIED: fresh session `ses_d50f88c9dffehT33QdGDHLrTVa` returned exactly `TEXT_OK` through `crucible-media/nemochonk-nano-95b-a7b-preview-ablit-fast`.
- VERIFIED: Crucible 0.58.0 is live at `192.168.8.40:8747` as PID 1525916; no restart performed in this session. Earlier PID 1504483 was stale.
- VERIFIED: fresh speech CLI run `sh_2af09d27d001O5dhj3P15jXQwS` ended with `Step interrupted` after timeout; no transcript was returned. The temporary Whisper process had already exited.
- VERIFIED: direct/gateway parity passed for text (`PARITY_OK`), streaming (`STREAM_OK` + `[DONE]`), and tools (`get_status` with `{}`); saved in `media-gateway-fresh-parity.json`.
- VERIFIED: direct gateway speech returned the exact JFK transcript with `finish=stop`; saved in `media-gateway-fresh-speech.json`.
- VERIFIED: direct gateway non-speech returned sine-wave/silence/synthesizer description with `finish=stop`; saved in `media-gateway-fresh-non_speech.json`.
- VERIFIED: direct gateway short video returned color-bar frames and telephone/busy/dial-tone audio with `finish=stop`; saved in `media-gateway-fresh-video.json`.
- VERIFIED: fresh non-speech session `ses_d50dd3261ffeJrD2DzFPnxjpDj` persisted `non_speech.wav` as `application/octet-stream` and ended with `Step interrupted`; no gateway sound description was returned.
- VERIFIED: fresh data-URL session `ses_d50e77c48ffemMef1GIMzgBHDt` also persisted `speech.wav` as `application/octet-stream`; its wait timed out and it was interrupted.
- VERIFIED: fresh video session `ses_d50d8409cffeme0lCibXaWcNw4` persisted `short_video.mp4` as `application/octet-stream`; it answered using local fixtures and prior result files, not a gateway media part.
- VERIFIED: OpenCode schema error count remained four historical errors after all fresh tests; no new schema error occurred.
- VERIFIED: negative control with invalid audio returned HTTP 400 `invalid_audio_part`, proving the gateway media test can fail.
- VERIFIED blocker evidence: fresh speech session `ses_d50f88c9dffehT33QdGDHLrTVa` persisted the WAV as `application/octet-stream` with inline source and `speech.wav` name; the model prompt contained text only.
- VERIFIED blocker evidence: gateway logged fresh requests with `parts: []` and `proxy_passthrough`, so no audio/video part reached its media pipeline.
- VERIFIED installed schema: `media` config contains only `image`; model `capabilities.input` accepts arbitrary strings and `compatibility.mediaInput` only has `assets|state|root` (decision requests).
- VERIFIED installed code: OpenCode has native `input_audio`/`video_url` conversion, but unsupported binary attachments can become text/error parts before provider request construction.

- [x] Baseline command outputs and test count — `UNIT_TESTS_PASS` (the test runner does not print a count).
- [x] OpenCode docs/schema citations and config diff — official V2 attachments guide plus installed 2.1.1 schema/code; native-backup diff is one package line.
- [x] Fresh test session ID and gateway log excerpts — sessions `ses_d50f88c9dffehT33QdGDHLrTVa`, `ses_d50e77c48ffemMef1GIMzgBHDt`, `ses_d50dd3261ffeJrD2DzFPnxjpDj`, `ses_d50d8409cffeme0lCibXaWcNw4`; media request IDs `621ba3472251`, `168ce67403f6`, `787b90d81168` and repeats.
- [x] Final files changed and explicit not-verified list — gateway `progress.md`, `claims.md`, `plan.md`, `/home/fahad/crucible/.crucible/QUALITY_NOTES.md`, this ledger, and temp integration/result scripts; no OpenCode config content edit was needed.

## Not verified

- Native OpenCode audio/video attachment end-to-end — BLOCKED: OpenCode 2.1.1 drops file and data-URL media before the gateway.
- Desktop UI attachment retry — NOT RUN; fresh CLI/API sessions were used instead.
- Long uncached media SSE — NOT RE-RUN; text streaming and short non-streaming media tests passed.

## Harness-agnostic Omni direction (2026-12-26)

- User requirement: the gateway must sit between the engine and any harness, giving the model native-like ability to handle videos and sound without an OpenCode plugin.
- VERIFIED: independent AI SDK harness passed speech, non-speech, and short video through the gateway with `HARNESS_AI_SDK_PASS`; results are in `C:/Users/user/AppData/Local/Temp/opencode/harness-ai-sdk-media-results.json`.
- VERIFIED: raw HTTP harness had already passed text/tools/streaming parity and all three media cases.
- VERIFIED: harness-neutral contract created at `/home/fahad/crucible-media-gateway/HARNESS.md`; README, progress, claims, plan, and QUALITY_NOTES updated.
- Memory updated: `Media gateway must mimic native Omni audio and video` now includes the harness-agnostic requirement.
- NOT VERIFIED: OpenCode 2.1.1 native prompt attachments remain a separate client-side blocker; the middleware goal is verified through raw HTTP and AI SDK harnesses.

## Standard OpenCode Omni reference and adapter verification (2026-12-26)

- VERIFIED standard reference: OpenCode's real Omni catalog uses `attachment: true` and `modalities.input`; its AI SDK path emits `input_audio` and `video_url`. The OpenCode 2.1.1 CLI MIME detector only recognizes images, PDF, and text, so raw WAV/MP4 prompt attachments become `application/octet-stream` even for a real Omni model.
- VERIFIED: standard AI SDK media path passed speech, non-speech, and short video with `HARNESS_AI_SDK_PASS`.
- VERIFIED: proxy packet endpoint passed speech and video with `OMNI_PACKET_PASS`; results are in `C:/Users/user/AppData/Local/Temp/opencode/omni-packet-results.json`.
- VERIFIED: actual `/omni` command completed video session `ses_d50aaf79cffeOxylN8Ph3tDqL1` and speech session `ses_d50a89a46ffefnes4bdEooe3fd`; OpenCode read the generated text/images and Nano returned Omni-like descriptions without a plugin.
- VERIFIED: gateway `UNIT_TESTS_PASS` after adapter change; only gateway restarted to PID 1531475, while Crucible remained on PID 1525916 and `CRUCIBLE_EXACT=1` was absent.
- Documentation updated: README, progress, claims, plan, HARNESS.md, and QUALITY_NOTES now record the standard reference and adapter evidence.

## Native OpenCode/OpenChamber Omni path via Gemini generate-content (2026-12-26)

- VERIFIED root cause correction: OpenChamber bundles OpenCode engine 2.6.6 (`resources/opencode-server/serve.mjs` + chunks), whose MIME detector recognizes audio/video and whose session filter forwards audio/video on Google `generate-content`/`interactions` APIs (video: only those; audio: also Responses). OpenCode Desktop CLI 2.1.1's older binary detector (`xue`) and `read` tool still reject WAV/MP4.
- VERIFIED gateway addition: `/v1beta/models/{model}:streamGenerateContent` and `:generateContent` translate Gemini `contents`, `systemInstruction`, `tools`, `toolConfig`, `generationConfig`, and `inlineData` audio/video/image parts to Crucible chat completions and translate text/reasoning/tool calls/usage/finish back to Gemini.
- VERIFIED direct endpoint: `GEMINI_GATEWAY_PASS` for text (`GEMINI_TEXT_OK`), speech audio (JFK transcript, `finish=STOP`), short video (six frames + telephone/busy/dial-tone, `finish=STOP`), and tool call (`get_status`). Results: `C:/Users/user/AppData/Local/Temp/opencode/gemini-gateway-results.json`.
- VERIFIED config safety: backup `C:/Users/user/.config/opencode/opencode.jsonc.backup-before-native-omni-gemini-20261226` (SHA-256 `3efdf12ed97acb0db6660669c3524ba6678201ed459f4db75454fe8c11d35673`), current config SHA-256 `ad88395b3844edc24664e533d27eb197515714951aa8e40be6f0e869ba04287e`; JSONC validation passed; diff is only `crucible-media` package (`@opencode/ai/providers/google`), baseURL (`/v1beta`), and local `apiKey`.
- VERIFIED native E2E on identical copied OpenChamber engine 2.6.6 with global config: text `ses_d507e5a25ffeXGWfu7pDGet5dN` (`NATIVE_GLOBAL_TEXT_OK`), audio `ses_d507df122ffexu9FJF5hljbbJA` (JFK transcript), video `ses_d507d92edffeLPDvVWDCU3fMId` (color bars + telephone labels), tool loop `ses_d507d03dbffen0MOQe1wg30k7W` (shell tool completed, `NATIVE_GLOBAL_TOOL_OK`).
- VERIFIED keepalive path: uncached 30s audio `ses_d507744ffffeJIMTaG3iTGal4U` took 11.154s gateway preprocessing with SSE keepalives and completed with transcript.
- VERIFIED active OpenChamber server PID 10928 hot-reloaded global config: `ACTIVE_OPENCHAMBER_TEXT_OK` (`ses_d50797d38ffeaLWEmX5RPqk0s4`, request `83cbd7212c60`) and `ACTIVE_OK` (`ses_d507912f7ffeCZR30BijKcYD3L`, request `9f9799a01fd1`).
- VERIFIED CLI 2.1.1 text + tool loop through Gemini endpoint (`CLI_TEXT_OK`, `CLI_TOOL_OK`); raw WAV/MP4 still dropped by its older detector/read tool.
- VERIFIED regression: `UNIT_TESTS_PASS`; AI SDK `HARNESS_AI_SDK_PASS`.
- VERIFIED scope: only gateway restarted (PID 1532766); Crucible PID 1525916 unchanged; `CRUCIBLE_EXACT=1` absent; no plugin created/re-enabled; Ciru/Halogen/Gufo untouched; no OpenCode process restarted.
- NOT VERIFIED: OpenCode Desktop CLI 2.1.1 raw WAV/MP4 attachments; they require OpenChamber's bundled engine or another harness using the native endpoints.

## Gateway upgrade: adaptive media sampling and richer audio features (2026-12-26)

- VERIFIED implementation: adaptive video sampling (`VIDEO_FPS=2`, `VIDEO_MAX_FRAMES=16`, `MIN_VIDEO_FRAMES=4`), scene-change detection (`VIDEO_SCENE_THRESHOLD=0.30`, `VIDEO_SCENE_MAX=6`), exact fractional timestamps, safe end fallback, parallel frame extraction (`VIDEO_PARALLEL=4`), and legacy `VIDEO_FRAMES` max-cap compatibility.
- VERIFIED audio upgrades: word timestamps (`AUDIO_WORDS_MAX=200`), language/word metadata, RMS/peak/ZCR/pitch features with configurable gating (`AUDIO_PITCH_MIN_RMS=0.02`, `AUDIO_PITCH_MIN_CONFIDENCE=0.35`), precise audio timeline, and metadata parts while preserving existing fields.
- VERIFIED cache version `v4` with configuration-aware keys, so old six-frame results are not reused.
- VERIFIED tests: `UNIT_TESTS_PASS`; direct text/streaming/tools parity (`PARITY_OK`, `STREAM_OK`, tool calls); `HARNESS_AI_SDK_PASS`; and `EVAL_PASS` for speech, speech-plus-music, scene-change video, short video, and long scene-change video. Results: `C:/Users/user/AppData/Local/Temp/opencode/gateway-improvement-eval.json`.
- VERIFIED measured improvements: `short_video.mp4` produces 9 frames instead of 6; 6s scene-change fixture produces 13 frames with scene changes at `00:02.00` and `00:04.00`; 20s fixture is capped at 16 frames with scene changes at `00:05.00`, `00:10.00`, and `00:15.00`; measured packet latency 62–500ms depending on cache state.
- VERIFIED native OpenChamber E2E through upgraded gateway: audio `ses_d5045c5caffe74jsJMGuAXc3ln`; video `ses_d50452ffcffeyR87VBAdrKqB4E` described red→blue at `00:02.00` and blue→green at `00:04.00` with 13 adaptive frames and audio RMS/ZCR features.
- VERIFIED scope: only gateway restarted (final PID `1539439`); Crucible PID `1525916` unchanged; `CRUCIBLE_EXACT=1` absent; no plugin or other service changes; temporary probe servers stopped.
- LIMITATIONS: inputs remain derived transcript/labels/sampled frames, not native audio/video tensors; video duration cap 120s and default frame cap 16; scene detection configurable and disableable with `VIDEO_SCENE_MAX=0`.

## Omni proxy router with small Omni sidecar (2026-12-26)

- VERIFIED model/hardware benchmark: selected `LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M` (2.17B parameters, 1.02GiB model) with ROCm llama.cpp b11960. Box has AMD Radeon 8060S gfx1151 with 44.5GiB free GPU memory at benchmark time, PyTorch 2.10 ROCm, and Transformers 5.24.1. Model offloaded 25/25 layers to GPU; mmproj estimated 851MiB.
- VERIFIED benchmark outputs: speech transcript correct at 87.3 t/s; HTTP audio prompt 278ms/generation 296ms; HTTP video valid JSON at 86.5 t/s with 1.39s prompt/2.46s generation. Small-model limitations recorded: scene timestamp errors and speech+music background misclassification.
- VERIFIED router implementation: `omni_router.py`, `omni_router.sh`, `omni_server.sh`, and `tests_router.py`. Text fast path to Nano; Omni HTTP media descriptions with structured JSON/cache; Nano final answers; gateway fallback on Omni errors. Router listens on 8781, Omni server on 8081, Nano on 8747, fallback gateway on 8780.
- VERIFIED tests: `ROUTER_UNIT_TESTS_PASS`, `ROUTER_INTEGRATION_PASS`, and `ROUTER_FALLBACK_PASS` (unavailable Omni port triggered gateway fallback and returned transcript).
- VERIFIED native OpenChamber E2E through router via SSH tunnel: audio `ses_d4e585fd2ffeGWo9PBxLudIO6J`; video `ses_d4e577cb0ffeM46OD14tgFn5Of`.
- VERIFIED A/B evaluation: `AB_EVAL_PASS` completed all five real-media comparisons; results in `C:/Users/user/AppData/Local/Temp/opencode/omni-router-ab-results.json` and `/home/fahad/omni-benchmark/omni-router-ab-results.json`. Router marker pass 3/5, gateway marker pass 5/5; gateway was stronger on `scene_changes` and `short_video`, so the initial live OpenChamber config remained on the gateway pending further tuning; the later path/URL verification switched it to the router.
- VERIFIED services/scope: Omni server supervised by `omni_server.sh` on PID `1557534`; router supervised by `omni_router.sh` on PID `1556727`; Crucible PID `1525916` unchanged; `CRUCIBLE_EXACT=1` absent; no plugin or other live service changes. Public Windows access to 8781 used an SSH tunnel because the ufw rule requires sudo; no firewall change was made.
- LIMITATIONS: small Omni model can misestimate scene timestamps and sound labels; A/B results show gateway is stronger on some fixtures. The router was initially opt-in; the final verified path/URL rollout makes it active with the gateway retained as fallback.

## Path-note and HTTP/video URL rollout (2026-12-26)

- [x] Implemented path-note and HTTP/video URL reference loading in chat and Gemini payloads, including native OpenChamber Gemini text parts without `type`; added safe size checks and large-media compression. Fixed duplicate system messages and stripped tools from media-description requests.
- [x] `ROUTER_UNIT_TESTS_PASS` passed on Windows and the box; `WINDOWS_ROUTER_REFERENCES_PASS` passed four real cases using the 273,908,188-byte MKV and MDN `flower.mp4`; box `ROUTER_INTEGRATION_PASS` and `BOX_ROUTER_REFERENCES_PASS` passed.
- [x] `ROUTER_FALLBACK_PASS` passed with Omni unavailable on port 9099; the gateway returned the expected speech transcript.
- [x] Final native OpenChamber E2E passed large-MKV session `ses_d4dc55968ffe0NtliesSJyZ1u2` and URL session `ses_d4dc4d599ffejgfiNnQSaTTLLi`, both with `TOOLS []`.
- [x] Active config `C:/Users/user/.config/opencode/opencode.jsonc` uses `http://127.0.0.1:8781/v1beta`; pre-switch and final backups exist, JSONC validation passed, and the pre-switch diff is only the baseURL line. Results: `C:/Users/user/AppData/Local/Temp/opencode/opencode-router-config-verification.json`.
- [x] Follow-up services: Windows router PID 26720 / Omni PID 18012; box router PID 1564220 / Omni PID 1561137. Gateway PID 1539439 and Crucible/Nano PID 1525916 unchanged; `CRUCIBLE_EXACT=1` absent; no plugin, Ciru, Halogen, or Gufo changes; temporary probe servers and tunnels stopped.
- [x] Updated box `README.md`, `progress.md`, `claims.md`, `plan.md`, `HARNESS.md`, and `/home/fahad/crucible/.crucible/QUALITY_NOTES.md`; this ledger is updated as the live claims record.
- [x] Additional negative/structure checks: missing path note returned HTTP 200 through fallback with `media_not_found` in the router log (`MISSING_REFERENCE_FALLBACK_PASS`); direct Omni response parsed as JSON with `scene_changes`, `audio_description`, and `visual_description` (`OMNI_STRUCTURED_PASS`).

## Gateway analysis precision augmentation (2026-12-26 follow-up)

- [x] Reused gateway `/v1/omni/packet` text analysis after router compression and included it in both the Omni prompt and the description sent to Nano. Nano is instructed not to invent timestamps or sound labels missing from the analysis.
- [x] `ROUTER_UNIT_TESTS_PASS`, `ROUTER_INTEGRATION_PASS`, `WINDOWS_ROUTER_REFERENCES_PASS`, and `ROUTER_FALLBACK_PASS` passed after the change.
- [x] Native scene fixture session `ses_d4d24f804ffeF1JONah5Xc8PTn` returned exact `00:02.00` and `00:04.00` scene changes plus `Silence`, `Dial tone`, and `Telephone` labels with RMS/ZCR measurements; native URL session `ses_d4d23cea5ffeekh6NDJyUqYrN3` passed with `TOOLS []`.
- [x] Updated box documentation and this ledger with the follow-up evidence and final PIDs. Remaining limitation: scene detection can miss changes in continuous gameplay, and Omni/Nano can still approximate details when exact analysis is unavailable.

## Public Ai Senses repository (2026-12-26)

- [x] Created public GitHub repo https://github.com/fhody125-web/Ai-Senses and verified `PUBLIC` visibility.
- [x] Pushed `main` commit `main` with 41 files: gateway, router, Windows launchers, verification scripts, tools, small test fixtures, and docs. Caches, logs, backups, virtualenvs, PID files, large media, model weights, and secrets were excluded.
- [x] Linked this OpenChamber session to the repo and updated box documentation and persistent memory.
