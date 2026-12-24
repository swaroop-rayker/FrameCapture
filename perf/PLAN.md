# Profiling: pipeline map and measurement plan

Step 1 of the performance work, for approval. Nothing has been profiled yet. Facts below
come from reading the code at `0d927c9` (cited as file:line) or from read-only queries on
2026-12-24. Anything marked **HYPOTHESIS** is unmeasured.

## 1. Pipeline map

```
system callback   capture            fc-capture                      fc-venc                                fc-mux
WGC FrameArrived ─► deque(4) ──────► CopyResource ─► encode_queue(8) ─► BGRA→NV12 ─► pacer ─► copy ─► AMF ─► mux_queue(64) ─► file
                    drop oldest       (copy 1)       drop oldest        (compute)            (copy 2)        blocks
                                       └► preview: compute ─► staging ─► fc-preview ─► shared memory ─► GUI
fc-audio (WASAPI loopback) ─► queue(64) ─► fc-aenc (resample, AAC) ────────────────────────► mux_queue(64)
fc-silence (10 ms tick) ─────┘ blocks
```

All textures stay on one adapter. "Behind" is what happens when the stage cannot keep up.

| Stage | API | Thread | Input queue | Memory | Behind |
|---|---|---|---|---|---|
| Capture | Windows Graphics Capture, 3-buffer pool (`wgc_capture.cpp:42,259`). Desktop Duplication as fallback | system callback | deque, 4 | GPU, BGRA8 | drops oldest, counted |
| Staging copy | `CopyResource` into a 9-slot ring (`video_pipeline.cpp:1222`) | `fc-capture` | ring, 9 | GPU to GPU, 8.29 MB | no free slot: frame dropped |
| Convert | D3D11 compute, BGRA to NV12 (`nv12_converter.cpp:223`) | `fc-venc` | encode queue, 8 | GPU | encode queue drops oldest |
| Pace | integer CFR grid (`video_pipeline.cpp:469`) | `fc-venc` | none | CPU | extra frames discarded; gaps filled with duplicates |
| Encode | libavcodec `h264_amf`, quality preset, CQP 20, 2 B-frames. `h264_nvenc` p5 or `libx264` elsewhere | `fc-venc` | NV12 pool, 32 | GPU to GPU, 3.11 MB (`h264_encoder.cpp:545`) | waits in the driver; the encode queue fills behind it |
| Mux | libavformat, MKV or fragmented MP4 (`muxer.cpp:627`) | `fc-mux` | 64 | CPU | **blocks** `fc-venc` and `fc-aenc` |
| Disk | `WriteFile` flushed after every packet (`muxer.cpp:502`) | `fc-mux` | OS cache | CPU | same as mux |
| Audio | WASAPI shared loopback, event driven, 20 ms | `fc-audio`, MMCSS Pro Audio | 64 | CPU | blocks; audio is never dropped |
| Preview | compute downscale to 960×540, 30 fps | `fc-capture`, then `fc-preview` | 3 surfaces | GPU to CPU | preview frame dropped, recording unaffected |

**GPU to CPU readbacks.** Preview only: 2.07 MB per frame at 30 fps, polled without blocking.
The `libx264` fallback also reads back every frame (`h264_encoder.cpp:489`); not used here.

**Extra full-frame copies.** Two per recorded frame: capture to staging, and NV12 into the
encoder's pool. The code says the second can be removed (`h264_encoder.cpp:540`).

**Per-frame allocations.** A shader resource view per convert and per preview dispatch
(`nv12_converter.cpp:203`, `preview_scaler.cpp:238`), an `AVPacket` per packet, a vector when
duplicates are emitted, deque nodes in capture.

**Blocking calls.** AMF's output poll and its full-queue wait on `fc-venc`; `mux_queue.push`
on `fc-venc` and `fc-aenc`; file writes on `fc-mux`; full finalize inside `stop_record`.

**Locks shared across stages.** D3D's device lock is the one that matters: capture, preview,
convert and the encoder all use one immediate context. The rest are short queue and counter
mutexes.

## 2. Suspects, from the code

| # | Suspect | Where | Status |
|---|---|---|---|
| 1 | Every captured frame is copied **and converted** before the pacer discards the surplus. This display runs at 144 Hz and recording is 60 fps, so up to 84 of 144 conversions per second are thrown away | `video_pipeline.cpp:461` runs before `:469` | order is fact; cost is HYPOTHESIS |
| 2 | Recording does not begin until the first audio packet arrives, and frames before it are discarded. If nothing is playing, that can take seconds | `video_pipeline.cpp:1201-1207`, `session_epoch.h` | **seen in existing logs**, below |
| 3 | The WGC frame is released when the callback returns, but its surface is read later on another thread. WGC may already have overwritten it: wrong or repeated content with no counter noticing | `wgc_capture.cpp:274-291` | HYPOTHESIS; the frame-ID test decides |
| 4 | Frames are stamped when the callback runs, not with WGC's own `SystemRelativeTime`. Scheduling jitter can move a frame into the wrong slot, giving a duplicate next to a discard | `wgc_capture.cpp:288` | HYPOTHESIS |
| 5 | The preview captures the screen for as long as the app is open, recording or not | `main_window.py:783` | fact; cost is HYPOTHESIS |
| 6 | When the encode queue displaces its oldest entry, that entry's ring slot is never returned. One of the nine slots is lost per recording that overflows | `video_pipeline.cpp:1224-1229` | fact from code; impact expected small |
| 7 | `fc-capture` runs at normal priority. The boosted `capture` thread only sleeps in a 10 ms loop | `wgc_capture.cpp:191,310` | fact; impact under load is HYPOTHESIS |

**Evidence for #2.** In the two engine logs on this machine, 14 of 451 sessions took over one
second to get from encoder selection to a running timeline; the worst took 12.4 s and the
median about 0.3 s. Some of those sessions are test runs. On 2026-08-17 a user recording lost
its first 2.2 s this way.

**Also in the logs, to check:** on 2026-09-21 the engine twice stopped because the GUI had
been silent past its 5 s heartbeat limit (8.2 s and 5.1 s).

**Probably not a bottleneck:** disk. A real 9-minute recording logged write p99 0.167 ms and
worst 13.3 ms.

## 3. Environment

| | Found |
|---|---|
| Machine | Lenovo 82XT, Ryzen 7 7840HS, 8 cores / 16 threads, 16 GB DDR5-5600 |
| GPUs | Radeon 780M, driver 32.0.11026.1 (February 2024). RTX 4050 Laptop 6 GB, driver 621.47 |
| Drives the display | **780M**. The 4050 reports its display as disabled |
| Captures and encodes | **780M for both**, `h264_amf`, from the engine's own selection log. FrameCapture makes no cross-adapter copy |
| Display | 1920×1080 at 144 Hz, 125% scaling, SDR |
| Windows | 11 Home 26H2, build 26300.10253. GPU hardware scheduling off |
| Power | AC, Balanced plan |
| Disks | Both NVMe. App and recordings on D: (WD SN770) |
| Settings | 60 fps, MP4, CQP 20, WGC, log level `error` |
| Free memory now | 2.5 of 15.2 GB, so background apps need closing |
| Antivirus | A third-party suite, active |

A game rendering on the 4050 still crosses to the 780M for display. Windows does that, with
or without recording; E against F separates it from our cost.

## 4. Measurement plan

| Scenario | How |
|---|---|
| A, B, C | As specified |
| D | New test-only window showing an incrementing ID at 60 fps. The file is decoded and the ID sequence compared with the window's own present log |
| E, F | Same built-in game benchmark, with and without recording |
| G | **Replaced.** Native is 1080p and the app's maximum is 60 fps, so G is identical to D. I propose D with the display at 60 Hz instead of 144, which isolates suspect 1 |
| H | 20 start/stop cycles, sampling handles, threads and private bytes after each |
| I | One 30-minute recording: beep and flash for A/V drift, plus temperatures, clocks and leaks |

**Machine time: about 1 h 45 min.** Seven scenarios × 3 runs × 2.5 min, H three times, I
once, and an instrumentation on/off comparison. It needs the machine unlocked and unused.

**Instrumentation.** `FC_PERF_TRACE=<dir>`, off by default: CPU timestamps at each stage
boundary, queue depths, and D3D11 timestamp queries around the GPU work, held in a
preallocated buffer and written after the recording stops. Overhead is D with it on against D
with it off.

**Tools**

| Need | Tool | State |
|---|---|---|
| CPU, GPU engine, VRAM, memory, handles, disk | `Get-Counter` | present |
| NVIDIA clocks and throttling | `nvidia-smi` | present, not on PATH |
| Game frame times | PresentMon | **missing**; portable, and your account is in Performance Log Users, so it should not need admin |
| Output PTS and frame-ID decode | ffmpeg + ffprobe | **missing**; portable |
| CPU call stacks, context switches | WPR/WPA | **missing**; installing and tracing both need admin |

Without WPR/WPA I can still time every stage and rank the bottlenecks. What is lost is
function-level attribution inside the AMD driver and Windows.

## 5. Budgets

I would keep your targets, with four changes:

- **CPU below 5% of the machine** allows 80% of one core. SPEC.md §25 asks for under 6% of
  *one* core, which is 0.375% of this machine. I will report both.
- **Duplicates in C are correct**: a constant-frame-rate file of a still screen is made of
  them. Only D's count is judged.
- **"Handles return to baseline after I"** fits H better. I will check both.
- **A/V drift below 40 ms** is looser than SPEC.md's 20 ms. I will judge against 20.
