# FrameCapture

An OBS-class screen recorder for Windows, built to survive the machine it runs on.

1080p SDR at 60 or 30 fps, MP4 or MKV, multi-channel AAC, hardware-encoded on whichever
GPU actually owns your display — and it keeps working when that changes underneath it.

**One rule sits above every other design decision here:**

> A failure anywhere in the pipeline must still produce a valid, playable output file.

Not "usually". A driver crash, a GPU switch mid-recording, a disk that stalls for half a
second, the app being killed outright — each of those ends with a file you can open. That
is the thing this project is actually about; everything below is in service of it.

---

## Why it exists

Hybrid-GPU laptops break screen recorders in a specific and infuriating way. On a MUX-less
chassis the internal panel is wired to the **integrated** GPU, not the discrete one, and
Windows will happily hand a recorder a duplication interface on the wrong adapter that
returns `S_OK` and produces solid black. Advanced Optimus then moves display ownership
*at runtime* — mid-recording — and most recorders respond by stopping, or by writing an
hour of black frames, or by leaving a file with no `moov` atom that no player will touch.

FrameCapture detects the adapter that owns the target output every time, re-detects it on
every topology change, rebuilds its device stack in **102–133 ms** when one is lost, and
writes fragmented MP4 throughout so that a killed process loses **under half a second**
instead of the whole recording.

---

## What it does

- **Capture** — Windows Graphics Capture (primary) or Desktop Duplication (fallback);
  whole display or a single window.
- **Correct colour** — BGRA→NV12 on the GPU, BT.709 limited range tagged in the encoder,
  the SPS VUI *and* the container. SMPTE patches round-trip within ±2 code values on both
  adapters, and limited-range black and white land on 16 and 235 rather than 0 and 255.
  HDR sources are detected and tone-mapped rather than reinterpreted into neon green.
- **Deterministic pacing** — one QPC clock, a CFR pacer with quantized duplicate indices.
  36,000 frames in ten minutes at 60 fps under 99% GPU load, **zero dropped**.
- **Audio that doesn't drift** — WASAPI loopback with a silence generator (loopback emits
  *nothing* during quiet passages, which is the single most common source of A/V desync in
  home-grown recorders), per-endpoint drift compensation, and stereo through 7.1 with the
  layout signalled correctly in all three places it has to be. Worst measured A/V offset:
  **−187 µs** against a 20 ms tolerance, over 1800 marks.
- **Per-application audio tracks** — up to six, MKV only, each on its own timeline,
  silence-padded from `t0`. An app that quits mid-recording leaves a full-length silent
  track, not a ragged one.
- **Pause and resume** that excise paused time from *both* streams equally.
- **Graceful degradation** — a documented seven-rung ladder ending in "stop capture,
  finalize the file successfully, report the exact cause".
- **A GUI that stays alive** while a fullscreen game is on top: an on-screen recording
  pill and toasts that are excluded from the capture itself, and global hotkeys that keep
  working during a 30-second save.

**What it deliberately does not do:** no microphone, no webcam, no virtual camera, no
streaming, no network of any kind. These are hard non-goals, not roadmap items. The engine
binds no sockets except its local IPC pipe.

---

## Screenshots

**None yet, and that is a gap rather than an omission.** SPEC.md §22 asks this file for
screenshots and there are no image assets in the tree. Until they are captured, the
window's layout is specified in SPEC.md §16.2:

```
┌────────────────────────────────────────────────────────────────┐
│ File   Edit   View   Tools   Help                    ─  □  ×   │
├────────────────────────────────────────────────────────────────┤
│                    [ PREVIEW SURFACE ]                         │
│                   16:9, letterboxed, GPU-blitted               │
├──────────────┬──────────────┬──────────────┬───────────────────┤
│  Sources     │ Audio Mixer  │  Controls    │   Status          │
│ ┌──────────┐ │ ┌──────────┐ │ ┌──────────┐ │ ● REC 00:14:22    │
│ │Display 1 │ │ │Desktop   │ │ │  START   │ │ 1920×1080 @60     │
│ │Window: … │ │ │▬▬▬▬▬▬░░░ │ │ │ RECORDING│ │ NVENC H.264 CQ20  │
│ └──────────┘ │ │  -6.2 dB │ │ └──────────┘ │ Dropped: 0 (0.0%) │
│  + − ⚙       │ └──────────┘ │ [   ❚❚    ]  │ Disk: 8.4 MB/s    │
│              │  🔊 ⚙        │ [ Settings ] │ GPU: RTX 4050     │
│              │              │ [   Logs   ] │                   │
└──────────────┴──────────────┴──────────────┴───────────────────┘

┌──────────────────────────────┐     ┌────────────────────────────┐
│ ● 00:14:22   1.42 GB  ❚❚  ■ │     │ ⚠ A keyboard shortcut is   │
└──────────────────────────────┘     │   unavailable              │
   the recording pill (F1)           └────────────────────────────┘
                                            a toast (F2)
```

The pill and the toasts are separate top-level windows, not children of the main one —
the point of them is that they stay on screen while the main window is buried behind a
fullscreen game. Neither ever appears in the recording, and neither leaves a black
rectangle where it was.

---

## System requirements

| | |
|---|---|
| OS | Windows 10 2004 (build 19041) or later. Windows 11 fully supported |
| GPU | Any Direct3D 11 capable adapter. Hybrid iGPU + dGPU laptops are the *design target*, not an edge case |
| Encoder | NVENC, AMF, or Quick Sync for hardware encoding; `libx264` software fallback if none is usable |
| Audio | Any WASAPI render endpoint |
| Disk | Whatever your recordings need, plus a 2 GB headroom threshold the engine enforces |

Windows only. There is no Linux or macOS build — the platform layer sits behind
interfaces so one could be added, but v1 does not implement it.

---

## Install

**There is no installer yet, and this section will not pretend otherwise.**

SPEC.md §21 specifies a per-user Inno Setup installer with an ARP entry, a clean uninstall
that prompts before deleting config and *never* touches recorded video, and an opt-in
updater. None of it is built. The licence question that blocked it is settled (see
[Licence](#licence)). One owner decision is left: **the updater needs network access**, which
is a hard non-goal of this project while SPEC.md §21.3 requires it.

Until then, build from source — it is four commands.

---

## Quick start (from source)

Prerequisites: Visual Studio 2022 17.8+ Build Tools with the **Desktop development with
C++** workload, Windows SDK 10.0.22621+, CMake 3.25+, Python 3.11+. You do **not** need a
Developer Command Prompt, and you do not need CMake on `PATH` — the VS install ships one.

```powershell
git clone --recursive <repo> && cd FrameCapture
.\scripts\bootstrap.ps1                              # vcpkg + Python venv + hooks
cmake --preset windows-msvc-release                  # first configure: ~13 min
cmake --build --preset windows-msvc-release --parallel
.\scripts\run-dev.ps1 -Gui
```

The first configure builds FFmpeg from source through vcpkg and takes about thirteen
minutes; subsequent ones are seconds. Budget ~2 GB of disk. If anything goes wrong,
`docs/BUILD.md` lists every failure that has actually been hit on this project and its fix.

Verify the build:

```powershell
ctest --preset windows-msvc-release --output-on-failure
```

That runs both tiers. The hardware tier needs a real GPU and a real audio endpoint, and it
will play audible tones and put a full-screen test pattern on your display — that is the
tests working, not a fault. See `docs/TESTING.md`.

---

## Documentation

| File | What's in it |
|---|---|
| [`docs/SPEC.md`](docs/SPEC.md) | The specification. Authoritative — when anything conflicts with it, it wins |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Process topology, subsystems, data flow, threading, state machines |
| [`docs/BUILD.md`](docs/BUILD.md) | Prerequisites, every command, every build failure hit so far and its fix |
| [`docs/CONFIG.md`](docs/CONFIG.md) | Every config key: type, range, default, effect, schema version |
| [`docs/IPC_PROTOCOL.md`](docs/IPC_PROTOCOL.md) | Message schemas, versioning, example exchanges |
| [`docs/ERROR_CODES.md`](docs/ERROR_CODES.md) | Every `FcError`: meaning, cause, remediation, log signature |
| [`docs/GPU_HANDLING.md`](docs/GPU_HANDLING.md) | Hybrid-GPU detection, adapter ownership, migration, MUX-less vs Advanced Optimus |
| [`docs/TESTING.md`](docs/TESTING.md) | How to run each tier and how to read the acceptance report |
| [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) | Measured benchmarks, methodology, per-stage budgets — and what is *not* measured |
| [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md) | SPEC.md §20's 22 failure-mode rows → the tests that cover them |
| [`docs/ENGINEERING_LOG.md`](docs/ENGINEERING_LOG.md) | The bug journal. Every non-trivial defect, root cause and lesson |
| [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) | Code style, the hard rules, the PR checklist, commit convention |
| [`CHANGELOG.md`](CHANGELOG.md) | Keep a Changelog, semver |

If you read only one beyond this file, read `docs/ENGINEERING_LOG.md`. It is where the
project's actual knowledge lives.

---

## Status

Milestone **M10** — installer, updater, docs, full acceptance suite.

- **21 of SPEC.md §20's 22 failure-mode rows are green** on the reference rig. Row 12 is
  Partial for a reason no test can fix: this machine has one audio endpoint, so an
  `IMMNotificationClient` firing on a *genuine* device change needs a second one.
- Chaos tier green at 30 minutes. Soak tier green at 90 s; §20.1's four-hour form has not
  been run.
- **BUG-058 is open and Critical.** A device rebuild that cannot join its encoder thread
  abandons it, and the recording stalls. A 30-minute chaos run produced a valid file
  containing 262 seconds of video. The file was playable — the prime directive held — and
  roughly 85% of the content was gone. The fix is a product decision, not a patch.
- Installer, updater and coverage tooling: not started, blocked as described above.

`docs/ACCEPTANCE.md` is the honest version of this section, including the coverage gaps
that are narrower than a whole row.

---

## Licence

**GPL-2.0-or-later.** See [`LICENSE`](LICENSE).

FrameCapture links FFmpeg built with x264, which is GPL, so the distributed program has to be GPL
too. In return it keeps a software encoder to fall back on when every hardware encoder fails.
Anyone who receives the program is entitled to its source.
