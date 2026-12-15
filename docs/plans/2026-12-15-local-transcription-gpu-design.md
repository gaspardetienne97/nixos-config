# Local transcription on the P2000, and Hermes self-improvement as proposals

Date: 2026-12-15. Status: design approved, plan next.

## Why

Task 13 test 3 (a YouTube video without captions) took 31 minutes for 6.4 minutes
of Haitian Creole audio, produced a garbled transcript, sent the owner ten
"still running" messages, and saved a nearly empty note. The Whisper model
download took about a minute of that; the rest was Whisper `small` on a busy
i5-8500, re-decoding windows it could not understand.

The server has an NVIDIA Quadro P2000 (Pascal, 5 GB, compute capability 6.1)
that does no work: it runs on `nouveau`, so neither Whisper nor Ollama can use
it. The owner does not want to pay for transcription, so everything stays local.

Separately, Hermes' background review keeps trying to patch the Nix-managed
`capture` skill. The patches are refused (external skills are read-only) and
lost. The owner wants them kept for periodic review instead.

## Decisions

| Question | Decision |
|---|---|
| Main model | NVIDIA Parakeet TDT 0.6B v3 (int8 ONNX, `onnx-asr`), on the CPU |
| Other languages | Whisper `large-v3-turbo` (faster-whisper), on the P2000 |
| Where transcription runs | A separate socket-activated service (one sandboxed process per request) |
| Ollama on the card | `ollama-vulkan` from the public cache, not a local CUDA build |
| Rebuild cost | CUDA build pinned to its own `nixpkgs-cuda` input, compiled for sm_61 only |
| Reboot | `nixos-rebuild boot`, then the owner reboots when ready |
| Whisper settings | Defaults: previous text as context, full temperature fallback |
| Parakeet on the card | Not now; a `device` setting, decided after measuring |
| Self-improvement | Skill changes become logged proposals; memory stays automatic |

## Part 1: Card and packages

**Driver** (`modules/system/nvidia.nix`, new):

- `hardware.nvidia.package = config.boot.kernelPackages.nvidiaPackages.legacy_580`.
  The 595 branch (nixpkgs `stable`) no longer supports Pascal; 580 does and
  builds on kernel 6.18.64.
- `hardware.nvidia.open = false`: the open kernel modules need Turing or newer.
- `services.xserver.videoDrivers = [ "nvidia" ]` (needed headless; also
  blacklists `nouveau`).
- `hardware.nvidia.nvidiaPersistenced = true`, so each request skips card
  initialisation.
- The Intel iGPU stays the console. `nvidia-smi` is available for checks.

**Ollama** (`modules/system/ollama.nix`):

- `services.ollama.package = pkgs.ollama-vulkan` (confirmed in cache.nixos.org).
- Pin the P2000 with `GGML_VK_VISIBLE_DEVICES`: the Intel iGPU also exposes
  Vulkan.
- Check the unit's device access and allow the NVIDIA nodes if needed.
- Update the "CPU-only: the P2000 is on nouveau" comment in
  `modules/knowledge-agent/ollama-models.nix`.

**Pinned CUDA build** (`flake.nix` plus a small overlay):

- New input `nixpkgs-cuda`, locked to the current nixpkgs revision. A plain
  `nix flake update` leaves it alone; bump it deliberately.
- From it: `ctranslate2` with `withCUDA = true`, `cudaPackages_12_9`
  (CUDA 13 dropped Pascal), `cudaCapabilities = [ "6.1" ]`, cuDNN on.
- `faster-whisper` from the main nixpkgs, with that `ctranslate2` swapped in.
  `onnx-asr` and `onnxruntime` (CPU) come from the public cache unchanged.
- The local store is the cache. No Attic, no ccache, no community CUDA cache
  (it only holds CUDA 13 and the default capabilities).

**Risk:** the current cuDNN may no longer support the P2000. If so, pin an
older cuDNN; if CUDA fails outright, Whisper runs on the CPU. Either way only
the rare non-Parakeet languages are affected.

## Part 2: The transcription service

**Units** (`modules/second-brain/stt.nix`, new):

- `second-brain-stt.socket`: `ListenStream=/run/second-brain/stt.sock`,
  `Accept=yes`, `MaxConnections=2`, mode 0660, group `hermes`.
- `second-brain-stt@.service`, one per connection:
  - `DynamicUser`, `IPAddressDeny=any`, read-only file system
  - `DevicePolicy=closed`, `DeviceAllow` for the NVIDIA nodes only
  - `MemoryMax`, and a `RuntimeMaxSec` matching the 45-minute audio cap

**Models** are fixed-output derivations (pinned by hash), so the service never
needs the network:

- Parakeet TDT 0.6B v3, int8 ONNX (about 670 MB)
- faster-whisper `large-v3-turbo` (about 1.6 GB)
- Silero VAD

**Protocol.** The client sends one JSON line (`{"language": "fr"}` or
`{"language": null}`), then the audio bytes, then closes its write side. The
service replies with one JSON object:

- success: `{"ok": true, "engine": "...", "device": "...", "language": "...", "cues": [[start_seconds, text], ...]}`
- failure: `{"ok": false, "error": "unusable" | "...", "detail": "..."}`

**Routing:**

1. ffmpeg converts the audio to 16 kHz mono.
2. Language: the caller's hint if given (for YouTube, the video's listed
   language), else Whisper language detection on the first 30 s.
3. One of Parakeet's 25 languages (bg, hr, cs, da, nl, en, et, fi, fr, de, el,
   hu, it, lv, lt, mt, pl, pt, ro, sk, sl, es, sv, ru, uk): Parakeet on the CPU,
   with Silero VAD segments for timestamps.
4. Anything else: Whisper turbo on the card with default settings
   (`condition_on_previous_text` on, full temperature fallback,
   `prompt_reset_on_temperature` 0.5, VAD filter). On CUDA errors or out of
   memory, retry on the CPU (int8) and report `device: cpu`.
5. Garbage check on the result: mostly repeated text, or too few words for the
   audio's length, returns `unusable`.

Parakeet's device is a setting (`cpu`, later possibly `cuda`). Moving it to the
card would need `onnxruntime` built with CUDA 12.9 from `nixpkgs-cuda`; decide
after timing a real video.

**Callers:**

- YouTube: `youtube.py` `_whisper()` becomes a socket call that passes the
  video's language as the hint. The duration cap stays.
- Voice notes: new `second-brain transcribe <file> --out <path>`. Hermes uses it
  through `stt.provider: local-asr` and `stt.providers.local-asr: { type: command,
  command: "... {input_path} --out {output_path}", timeout: 600 }`, replacing
  its built-in Whisper `small`.

## Part 3: Errors, testing, rollout

**Errors:**

| Failure | Result |
|---|---|
| Socket unreachable or service fails | `ToolError("transcription service unavailable")`; nothing saved |
| Card missing or out of memory | Whisper on the CPU, reply says `device: cpu` |
| `unusable` | Capture says so and saves nothing |
| Too long | Duration cap and `RuntimeMaxSec`; the client timeout is slightly longer |

Capture skill rules: at most one "transcribing about N min" message, then only
the result; never save a note from an `unusable` transcript.

**Tests** (pytest, models replaced by fakes): protocol parsing, routing (hint
over detection, language sets), the garbage check, client error mapping, the
`youtube.py` integration, and the `transcribe` command's output file. Nix
builds of the pinned library, the model derivations and the system.

**Rollout:**

1. Build and test here, including the pending undo fix (`5282373`), the refresh
   fix (`0d166a4`) and the new capture rules.
2. The owner runs one script: `nixos-rebuild boot`.
3. The owner reboots when ready; driver, Ollama and transcription come up
   together.
4. `/new` in Telegram.
5. Acceptance:
   - `nvidia-smi` shows the P2000 on driver 580
   - `ollama ps` shows a model on the card
   - an English video without captions goes to Parakeet
   - a French clip goes to Parakeet
   - a Creole video goes to Whisper on the card
   - a voice note (Task 13 test 5) goes through the new voice-note command
   - a music or noise clip is rejected as `unusable`

   Then record the timings, re-run Task 13 tests 3 and 6, and
   `undo 72b2111`.
6. Rollback: the previous generation in the boot menu (needs a screen and
   keyboard), or `nixos-rebuild switch --rollback` over SSH.

## Part 4: Self-improvement as proposals

Hermes' shell hooks run a command before a tool call, with the call's arguments
on stdin, and can block it.

- Config:
  - `hooks.pre_tool_call: [{ matcher: "skill_manage", command: "second-brain propose-hook", timeout: 10, fail_closed: true }]`
  - `hooks_auto_accept: true`: the command comes from Nix, not from the agent.
- `propose-hook` reads the call:
  - `view` and `list` pass.
  - `create`, `edit`, `patch`, `delete`, `write_file` and `remove_file` are
    appended to `/var/lib/hermes/second-brain/proposals.jsonl`. Each record has
    the time, session, skill, action and the full arguments (the before and
    after text).
  - The call is then blocked with "Recorded as proposal #N for the owner's
    review. Not applied; do not retry."
- This also stops Hermes creating new local skills that apply immediately.
- `second-brain proposals` lists pending proposals, merging identical repeats.
  `done <id>` and `reject <id> <reason>` record decisions in a sidecar file.
- A weekly Hermes cron job sends "N proposals waiting". A monitor script keeps
  it silent at zero.
- Review: the owner asks a coding agent to review the proposals. Good ones
  become commits to `modules/second-brain/skills/`; the rest are rejected with
  a reason.
- Hermes' `memory` tool (facts about the owner and setup) stays automatic.
- Proposals stay outside the vault: they can quote private conversations, and
  the vault syncs to more devices.

## Out of scope

- Jellyfin NVENC transcoding on the P2000 (possible later; same driver).
- Parakeet on the card until measured.
- Paid or cloud transcription.
