# AGENTS.md - FrameCapture

Working agreement for any coding agent or contributor. `docs/SPEC.md` defines **what** to build and wins any conflict; say so when you find one. This file covers **how**. Read the relevant SPEC section before writing code; do not infer requirements.

Keep this file under 24,000 bytes: some tools cut rule files off beyond that. Detail belongs in `docs/`. Code comments cite `CLAUDE.md §N`, the predecessor of this file; its rules are restated here.

## Prime directive

> **A failure anywhere in the pipeline must still produce a valid, playable output file.**

Only disk-full or file-handle loss may violate this, and both must be detected in advance. If a change could leave an unplayable file under any failure mode, stop and raise it first. A green prime-directive test is a floor: BUG-058 passes it while losing 85% of a recording.

---

# 1. Project Overview & Architecture

A Windows screen recorder: 1080p SDR at 60 or 30 fps, MP4 or MKV, H.264 and multi-channel AAC. It is designed for hybrid-GPU laptops whose active adapter changes at runtime. Personal hobby project, never commercial, **GPL-2.0-or-later** (x264 is linked on purpose, as the software fallback).

Two processes:

- **Engine** (`framecapture-engine.exe`, C++20): all capture, encode, mux and config writes.
- **GUI** (Python 3.11+, PySide6): control plane only. It owns the window, hotkeys and the engine's lifetime.

They speak JSON over a named pipe. The only media that crosses is a 960x540 preview in shared memory.

### Entry points

| What | Where |
|---|---|
| Engine | `engine/app/main.cpp` (thin; `--serve` runs the control plane) |
| Engine service, IPC commands | `engine/core/ipc/engine_service.cpp` |
| Recording lifecycle | `engine/core/pipeline/recording_session.cpp`, `video_pipeline.cpp`, `audio_path.cpp` |
| GUI | `gui/framecapture_gui/__main__.py`, `main_window.py`, `engine.py`, `ipc/client.py` |

### Directories

| Path | Contents |
|---|---|
| `engine/core/` | `fc_core` static library. **All** logic lives here so tests can link it |
| `gui/framecapture_gui/` | GUI package; `gui/tests/` holds pytest |
| `tests/unit`, `integration`, `chaos`, `soak` | GoogleTest: CPU tier, GPU tier, fault injection, long runs |
| `tests/tools/` | Synthetic source, crash recorder, audio target, performance probes |
| `ports/ffmpeg/` | FFmpeg feature whitelist. Adding a line is a spec change |
| `perf/` | Profiling kit and `REPORT.md` |
| `docs/` | Start with `ARCHITECTURE.md`; `ENGINEERING_LOG.md` is the bug journal |

### Data flow

```
WGC or DDA -> fc-capture -> encode_queue (8, drops oldest) -> fc-venc -> mux_queue (64, blocks) -> fc-mux -> disk
              ring copy                                       pace, BGRA->NV12, encode             only muxer writer
                 '-> preview downscale -> fc-preview -> shared memory -> GUI
WASAPI loopback -> fc-audio -> queue (64, blocks) -> fc-aenc (resample, AAC) -> mux_queue
                   fc-silence fills the gaps
```

Per-app audio (MKV only, up to 6 tracks) gives every track its own loopback, silence and AAC thread.

### Decisions to preserve

- **QPC is the only media clock.** Audio and video share one epoch `t0` and one paused total.
- **Create the D3D device on the adapter that owns the target output**, and encode where the pixels already are. Re-detect on every topology change.
- **Only `fc-mux` touches the `AVFormatContext`.**
- **MP4 is written fragmented, then remuxed to progressive** on a clean stop, so a crash still leaves a playable file.
- **Constant frame rate**, timebase 1/60000. Fillers repeat the *last* picture. SPEC §7.2 was amended on 2026-12-24.
- **Degradation is a ladder** (SPEC §13) that ends in "stop and finalize successfully".

### Open decisions: ask the owner, do not guess

- BUG-058: what to do when a wedged driver stops the encoder thread from joining.
- The updater needs network (SPEC §21.3), which is a hard non-goal.
- SPEC §13 rungs 1 and 2 cannot be done through libavcodec on hardware encoders (rung 2 works on x264 only).
- BUG-021: MP4 audio starts 21 ms late. The remaining fix trades away crash safety.
- Whether `h264_amf` avoids system memory *inside* FFmpeg. `test_amf_zero_copy` proves only our half.
- Others: "Open questions for the owner" in `docs/ACCEPTANCE.md`.

### Snapshot, 2026-12-24 (delete when stale)

- `m10-licence-ci-profiling` is PR 1: licence, CI, profiling kit and this file. The owner merges it.
- `perf-fixes` holds five measured fixes (BUG-059 to 063), local and unpushed. `ipc/pipe.py`, those bug entries and the SPEC §7.2 amendment exist only there until it merges. It lacks PR 1's CI commit `2787c0f`, so merge PR 1's branch in first.
- Still to do: fix the uptime-dependent test in section 3, run all test tiers with the five fixes, then open the second PR. Results are at the top of `perf/REPORT.md`.

---

# 2. Commands & Environment

Windows and PowerShell only. Needs VS Build Tools 2022 17.8+ (C++ workload), Windows SDK 10.0.22621+ and Python 3.11+.

CMake ships with Visual Studio and is usually **not on `PATH`**. In each new shell (adjust version and edition):

```powershell
$env:PATH = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin;$env:PATH"
```

### Build and run

```powershell
.\scripts\bootstrap.ps1                                   # once: vcpkg and the GUI venv
cmake --preset windows-msvc-release                       # first time ~13 min (builds FFmpeg); not hung
cmake --build --preset windows-msvc-release --parallel
.\scripts\run-dev.ps1 -Gui                                # the app; no flag = engine only; -Probe = print GPU info
.\scripts\install-local.ps1                               # desktop icon; -Uninstall removes it
```

Presets: `windows-msvc-debug`, `windows-msvc-relwithdebinfo`, `windows-msvc-release`.

### Test

```powershell
ctest --preset windows-msvc-release -LE gpu --output-on-failure    # CPU tier, ~80 s
ctest --preset windows-msvc-release -L  gpu --output-on-failure    # GPU tier, ~15 min, needs the real machine
$py = "$env:LOCALAPPDATA\FrameCapture\tools\guivenv\Scripts\python.exe"
& $py -m pytest gui/tests -m "not engine"                          # hardware-free
& $py -m pytest gui/tests -m engine                                # spawns and records with a real engine
.\build\windows-msvc-release\bin\fc_tests.exe     --gtest_filter=FramePacer.*         # one CPU suite
.\build\windows-msvc-release\bin\fc_gpu_tests.exe --gtest_filter=CfrExactnessTest.*   # one GPU suite
```

Running the GPU tier:

- Screen **unlocked and awake**, nothing else running, especially not lint. A locked session records one frame.
- Expect audible tones and full-screen patterns.
- `fc_gpu_tests.exe` can print its result and never exit. Trust the `PASSED`/`FAILED` line.
- Also run the binary directly: one process for all tests is stricter than ctest's one per test (BUG-049).

### Lint and gates

```powershell
.\scripts\lint.ps1 -Strict       # clang-format, clang-tidy, banned patterns, ruff, mypy; -Fix formats, -SkipTidy is fast
.\scripts\pr-gates.ps1           # LICENSE and documentation pairs; -SelfTest checks the gate itself
```

clang-tidy needs a compile database. **Regenerate it after adding a `.cpp`** (from a Developer PowerShell if CMake cannot find the compiler):

```powershell
cmake -B build/tidy -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON --preset windows-msvc-debug
```

Lint tools live in `%LOCALAPPDATA%\FrameCapture\tools\lintvenv`. CI pins clang-format and clang-tidy 22.1.8.

### Profiling

`.\perf\run.ps1 -Scenarios D` runs one scenario; no argument runs them all (~2 h). To compare two engines, **alternate them** with `perf/run.py --engine`. Runs hours apart are not comparable.

### Environment variables (all optional; none is a secret)

| Name | Effect |
|---|---|
| `FC_LOG_LEVEL` | Engine log level, overrides config |
| `FC_PERF_TRACE` | Folder for stage timings; off when unset |
| `FC_ENGINE_EXE` | Engine binary the Python tests use |
| `FC_LOOPBACK_SECONDS`, `FC_AV_SYNC_SECONDS`, `FC_SUSTAINED_SECONDS`, `FC_MULTITRACK_SECONDS`, `FC_SOAK_SECONDS`, `FC_CHAOS_SECONDS`, `FC_AUDIO_DRIFT_MINUTES` | Lengthen a long test. Exit-criterion values: `docs/TESTING.md` §2 |
| `FC_CHAOS_SEED` | Replays a chaos run |
| `FC_RUN_SOAK`, `FC_REMUX_INPUT` | Long capture/throughput runs; file for the finalize benchmark |
| `FC_ENGINE_SESSION`, `FC_ENGINE_JOB` | Set by the GUI for its engine; do not set by hand |
| `VCPKG_ROOT` | External vcpkg, used only if there is no in-repo clone |
| `X_VCPKG_ASSET_SOURCES` | Workaround for "curl error 35" (section 3) |

User data is in `%LOCALAPPDATA%\FrameCapture`: `config.toml`, `Logs\`, `crashes\`. Tests and scripts must restore the config they touch.

### CI and Git

- Hosted CI (`ci.yml`) runs gates, lint, build, CPU tests and hardware-free pytest. It cannot run the GPU tier, which would pass meaninglessly. **Report GPU results in the PR.**
- `main` is protected: a PR with "Repository gates" and "Build and test" passing. The owner merges.
- **Never register a self-hosted runner**: the repository is public, so a stranger's PR would run code on the owner's PC.
- Commit or push only when asked. Conventional Commits: `fix(audio): stop drift advancing across a pause`. The body says why, with the measurement.

---

# 3. Codebase Quirks & Gotchas

`BUG-NNN` entries are in `docs/ENGINEERING_LOG.md`. Search it before debugging: most traps here have already been sprung once.

### GPU and capture

- **DXGI can succeed and hand you nothing.** A duplication on the wrong adapter returns `S_OK` and black frames.
- **WGC sends nothing while the screen is still.** Silence is not a fault; ask the backend whether it is `running()` (BUG-045). It also withholds frames above 60 Hz unless `MinUpdateInterval` is lowered (BUG-061).
- **Never wait inside `AcquireNextFrame`.** It holds the device lock and starves the encoder. Wait on vblank, then ask with timeout 0 (BUG-063).
- **Capture, preview, convert and encode share one D3D11 context.** Each bind-and-dispatch sequence needs `gpu::ScopedDeviceLock`, or the picture is wrong while every counter looks perfect (BUG-044).
- **Conversion overwrites its single output texture.** Submit fillers before converting the next frame (BUG-059).
- Use `B8G8R8A8_UNORM`, **not** `_UNORM_SRGB`: the latter decodes gamma twice. Tag colour in the encoder, the SPS VUI and the container.
- A source in `R16G16B16A16Float` means HDR is on. Tone-map it; never reinterpret the bits.
- Set DPI awareness before any question about the screen (BUG-004).
- Hold the process MTA. WinRT's factory cache outlives apartments, so the *second* recording crashes without it (BUG-037).

### Encoders and FFmpeg

- **Test both vendors.** NVENC emits no extradata without `GLOBAL_HEADER` (BUG-006) and needs its private `profile=high` (BUG-028).
- The hardware frame pool (32) is not the input queue (8). A failed `av_hwframe_get_buffer`, or `EAGAIN`, is backpressure: drain and retry (BUG-007, 011).
- Zero in an FFmpeg hardware context is a request, not a default. Pool bind flags are probed per adapter (BUG-001).
- `avformat_write_header` may change stream timebases. Rescale from the encoder's own (BUG-015).
- Encoder parameter sets are fixed once the header is written, so an encoder cannot simply be reopened mid-file.
- 5.1 must use *back* channels; AAC cannot signal side channels (BUG-017). Never up-mix beyond the endpoint (BUG-048).
- Do not use `faststart` for the final MP4. It writes the file twice (BUG-046).
- Segment splits must land on a keyframe.

### Audio

- **WASAPI loopback emits nothing when nothing plays.** Without the silence generator a 30-minute file holds 22 minutes of audio.
- **After any `AudioTimeline` change, run with `FC_LOOPBACK_SECONDS=300`.** One bad fix passed every test and produced 76 s of audio in 300 s (BUG-042).
- Jitter is not missing audio, a clamp is not a trim, and arrival order says nothing about time (BUG-014, 016, 042).
- Create and pump WASAPI interfaces on the same thread (BUG-009). Activation handlers must be agile (BUG-047).

### GUI and IPC

- **Open the pipe with overlapped I/O** (`ipc/pipe.py`). Plain `open()` delays every command by up to 500 ms (BUG-060).
- Never block the Qt thread on a stop. Finalizing takes seconds and kills repaints and hotkeys.
- PySide may delete a `QMenu` returned by a getter. Create menus through `MainWindow._add_menu` (BUG-054).
- Styling is invisible to state assertions. Test with the real stylesheet and look at the result (BUG-050, 051).
- Overlays need `WDA_EXCLUDEFROMCAPTURE`, set only in `overlay/exclusion.py`. `WDA_MONITOR` paints a black box into recordings.
- Overlay tests need a real window, not Qt's `offscreen` platform.
- The engine owns the output filename's extension. The GUI must use the path it echoes back (BUG-043).

### Tests

- **Counts and timestamps cannot see content.** Read the barcode in the decoded frames.
- Injected fakes skip the real code. Keep one test on the production path (BUG-037, 038).
- **Uptime matters.** Bad QPC arithmetic overflows after minutes (BUG-019). `AppAudioTracksTest.ATrackFollowsItsExecutableBackWhenTheApplicationReturns` fails or crashes in about 1 run of 7 once the PC has been on for ~2.5 h: its fixed `kT0` is then in the past.
- One lucky run is not a result. Repeat timing- or phase-dependent measurements.
- `long` is 32 bits on Windows (BUG-056).

### Build and tooling

- **vcpkg "curl error 35" is not a proxy problem.** Certificate revocation checks are failing. Set `X_VCPKG_ASSET_SOURCES` as in `docs/BUILD.md` §4.1.
- Touching `ports/ffmpeg/`, the vcpkg baseline or its feature list rebuilds FFmpeg (~13 min).
- **Line endings:** the index is LF, `autocrlf` is off, and some working copies are CRLF. If `git diff --stat` shows a whole file changed, restore its line endings.
- `Copy-Item` keeps the old timestamp, so MSBuild skips the rebuild. Touch restored files.
- Do not include `functiondiscoverykeys_devpkey.h`; it breaks clang-tidy for the whole file (BUG-010).
- No debugger is installed on the reference PC. Read minidumps with DbgHelp from a script. The *unloaded* module list is often the answer (BUG-037).
- A fresh engine build may be held ~25 s by antivirus sandboxing (`docs/BUILD.md` §6).

---

# 4. Coding Conventions & Preferences

### C++

- C++20, MSVC, `/W4 /permissive- /WX`. No warning suppression without a comment justifying it.
- RAII for everything: `ComPtr`, `unique_ptr`, and the FFmpeg wrappers in `engine/core/ffmpeg/av_raii.h`.
- Recoverable failures return `Result<T, FcError>`; propagate with `FC_TRY` and `FC_TRY_ASSIGN`. Exceptions never cross a thread or the IPC boundary.
- Check every `HRESULT` with `FC_HR`, `FC_HR_AS(expr, error)` (preferred, more specific) or `FC_HR_LOG` in teardown.
- Log with `FC_LOG_*` and `LogFields`. Do not claim a cause in a log line unless the code checked it.
- Name every thread, join with a deadline, and mark its catch-all `// FC_THREAD_ENTRY`.
- Naming: `PascalCase` types, `snake_case` functions and variables, `kCamelCase` constants, trailing `_` on private and protected members, `FC_` macros, `#pragma once`.
- clang-format decides layout (LLVM base, 4 spaces, 120 columns). Never hand-format.

### Python

- 3.11+, `ruff`, `mypy --strict`, type hints everywhere, 120 columns, `pathlib`, no `print` in the GUI.
- **No media processing**: no numpy, PIL or codecs in `gui/`. The preview is a `QImage` over shared memory.

### Banned

| Banned | Instead |
|---|---|
| `catch(...)` outside a thread entry; empty catch | Catch by type and log |
| Raw `new`/`delete`, owning raw pointers | RAII |
| Unchecked `HRESULT` | `FC_HR*` |
| Unbounded queues | `BoundedQueue` with an explicit drop policy |
| Blocking, allocating, disk I/O, or logging above `TRACE` on capture or audio threads | Hand off through a queue |
| A mutex held across a D3D call (except `ScopedDeviceLock`) or a disk write | Copy out, then release |
| Dropping audio or encoded packets | Degrade video instead |
| `GetTickCount`, `system_clock`, `time()`, `timeBeginPeriod` | `timing::qpc_now_ns()` |
| `assert` for production errors; `exit()` outside `main` | `Result` |
| Per-frame logging at `INFO` or above | The 2 Hz stats event |

`// FC_LINT_OK` with a reason is the escape hatch for the pattern check. Use it rarely.

### Never add

- Microphone, webcam, virtual camera, streaming, injected graphics hooks, or **any network capability**. If a task seems to need one, stop and ask.
- Segmentation enabled by default.
- Scaffolding for later: empty files, stubbed HEVC/AV1, Linux backends.

### Working style

- Interface first, then the test, then the implementation. Ask when the spec is ambiguous.
- **Not done until its named test passes.** Prove a regression test by reverting the fix and watching it fail.
- Never weaken an assertion because it failed on hardware. Find out why first.
- Use the synthetic source or a test window, never whatever is on the desktop.
- **Report numbers, not adjectives**, and say plainly what was not verified and why.
- One performance change at a time. Measure before and after, and revert anything within noise.

### Documentation, in the same commit

| Change | Update |
|---|---|
| Config key | `docs/CONFIG.md` |
| `FcError` | `docs/ERROR_CODES.md` |
| Non-trivial bug | `docs/ENGINEERING_LOG.md`: symptom, investigation, root cause, fix, regression test, lesson |
| User-visible change | `CHANGELOG.md`, in the user's terms |
| Thread, queue policy or subsystem boundary | `docs/ARCHITECTURE.md` |
| Failure-mode coverage; new measurement | `docs/ACCEPTANCE.md`; `docs/PERFORMANCE.md` |
| IPC message; build step or build failure | `docs/IPC_PROTOCOL.md`; `docs/BUILD.md` |
