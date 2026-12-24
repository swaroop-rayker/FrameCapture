# Architecture

SPEC.md §22 asks this file for "process topology, subsystem responsibilities, data
flow diagrams, threading model, state machines". It is the map you read before
changing something, so that a change lands in the layer that owns the problem.

**This file describes what is built, not what is planned.** Where the tree diverges
from SPEC.md — and it does, in four places — the divergence is stated in §9 rather
than smoothed over. Per SPEC.md §22 this file is a merge gate: a change that moves a
responsibility between subsystems, adds a thread, or changes a queue's policy updates
it in the same commit.

Numbers quoted here are measured on the reference rig and carry a pointer to the test
that produced them. `docs/PERFORMANCE.md` holds the measurements themselves;
`docs/ACCEPTANCE.md` holds the mapping from SPEC.md §20's rows to the tests.

---

## 1. The shape of the thing, in one paragraph

Two processes. A C++20 engine owns every byte of media and every piece of hardware; a
Python/PySide6 GUI owns the config file, the engine's lifetime, and the window. They
speak JSON over a named pipe, and the only media that crosses between them is a
downscaled preview in shared memory that the GUI wraps a `QImage` over and never
copies. Inside the engine, capture, colour conversion, encoding and muxing are
separate threads joined by **bounded** queues, and every design decision downstream of
that follows from one rule: *a failure anywhere in the pipeline must still produce a
valid, playable output file.*

---

## 2. Process topology, and why there are two

```
┌───────────────────────────────┐         ┌─────────────────────────────────────────┐
│ framecapture-gui  (Python)    │         │ framecapture-engine.exe  (C++20)        │
│                               │         │                                         │
│ • window, settings, overlay   │  named  │ • capture, colour, encode, mux          │
│ • hotkeys, notifications      │  pipe   │ • all D3D11, WASAPI, FFmpeg             │
│ • owns config.toml's *edits*  │◄───────►│ • owns config.toml's *writes*           │
│ • owns the engine's lifetime  │  JSON   │ • one instance per user session         │
│                               │   RPC   │                                         │
│ • zero media processing       │         │                                         │
│                               │◄────────┤ preview: named SHM, 3-slot ring,        │
│   QImage over SHM, no copy    │  SHM    │ 960×540 BGRA @ 30 fps, read-only to GUI │
└───────────────────────────────┘         └─────────────────────────────────────────┘
```

The split is not decoration. Three properties depend on it:

- **A GUI crash cannot corrupt a recording.** PySide6 is a large surface with its own
  event loop, its own C++ layer and its own failure modes. The file being written is
  on the other side of a process boundary from all of it. When the GUI dies, SPEC.md
  §3.1's heartbeat makes the engine *finalize* — measured at **5209 ms** from
  `TerminateProcess` on the host to a valid file with no orphan
  (`OrphanPreventionTest.KillingTheHostLeavesNoEngineAndAFinalizedFile`, gpu).
- **The hot path never touches a garbage collector.** CLAUDE.md hard rule 4 forbids
  allocation on the capture and audio threads; that rule is unenforceable in a process
  that has a GIL and a collector in it.
- **The engine is testable without a GUI.** All logic lives in `fc_core`, a static
  library, so 434 CPU-tier and 202 GPU-tier tests link it directly and never spawn a
  process. `engine/app/main.cpp` is a thin shell around it.

### 2.1 Lifecycle (SPEC.md §3.1)

The GUI spawns the engine **suspended**, into a Windows **Job Object** carrying
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, then resumes it. An engine that outlives its GUI
while holding a capture session and an open file handle is the failure this exists to
prevent (§20 row 13).

- **Bidirectional heartbeat**, 1 s interval / 5 s timeout, on `fc-heartbeat`.
- **GUI heartbeat lost →** the engine finalizes the current recording cleanly and
  exits. It does *not* discard the file. This is the rule that conflicts with
  `KILL_ON_JOB_CLOSE` when the GUI is *killed* rather than closed; the resolution is
  recorded as open question 9 in `docs/ACCEPTANCE.md`, and the timeout is what the
  5209 ms above is mostly made of.
- **Engine heartbeat lost →** the GUI reports `ENGINE_UNRESPONSIVE` and offers
  "Recover last recording", which runs §10.4's repair path (`mux/recovery.cpp`).
- The engine also installs a console control handler and a hidden message window for
  `WM_QUERYENDSESSION` / `WM_ENDSESSION`, so an OS shutdown writes a trailer.
- **One engine per user session**, enforced by a named mutex —
  `IPC_ENGINE_ALREADY_RUNNING` on the second.

---

## 3. Engine subsystems

Directory → responsibility. Everything below lives under `engine/core/`.

| Directory | Owns | Key types |
|---|---|---|
| `clock/`, `timing/` | The only clock in the system. QPC, the session epoch, paused-time accounting, and the CFR pacer | `QpcClock`, `SessionEpoch`, `PauseClock`, `FramePacer` |
| `gpu/` | Adapter enumeration, HMONITOR→output→adapter resolution, encoder capability probing, device creation, and runtime topology watching | `GpuTopology`, `AdapterSelector`, `EncoderProbe`, `D3dDevice`, `DeviceWatcher`, `CrossAdapterProbe` |
| `capture/` | Two backends behind one interface, plus source resolution | `IScreenCapture`, `wgc/`, `dda/`, `SourceResolver`, `CaptureFactory` |
| `color/` | BGRA→NV12 on the GPU, and the HDR tone-map branch | `Nv12Converter`, `bgra_to_nv12.hlsl`, `tone_map.hlsli` |
| `encode/` | libavcodec wrappers for video and audio | `H264Encoder`, `AacEncoder`, `VideoEncoder` (interface) |
| `audio/` | WASAPI loopback, the silence generator's arithmetic, resampling, drift | `LoopbackCapture`, `ProcessLoopback`, `AudioTimeline`, `DriftCompensator`, `Resampler` |
| `mux/` | The single `AVFormatContext` owner, MP4 finalization, segment planning, recovery | `Muxer`, `SegmentPlanner`, `recovery.cpp` |
| `pipeline/` | Orchestration — the objects that own threads and wire the above together | `RecordingSession`, `VideoPipeline`, `AudioPath`, `AppAudioTracks` |
| `health/` | The rolling 3 s window and the degradation ladder | `HealthMonitor` |
| `preview/` | §15.2's shared-memory ring, its downscale shader and its writer | `PreviewRing`, `PreviewScaler`, `PreviewWriter` |
| `ipc/` | The named pipe, the framing, the protocol enums, the service loop | `PipeServer`, `PipeClient`, `Protocol`, `EngineService`, `Lifecycle` |
| `config/` | `config.toml`, its schema, and the ordered migration chain | `Config`, `ConfigSchema`, `migration.cpp` |
| `error/` | `Result<T, FcError>`, the `FC_HR` macro, the error domain | `Result`, `FcError`, `hresult.h` |
| `logging/` | Structured logging, the in-memory ring the GUI reads, crash handling | `Logger`, `RingSink`, `CrashHandler`, `SessionPreamble` |
| `ffmpeg/` | RAII wrappers for every FFmpeg object. There are no raw FFmpeg handles anywhere else | `av_raii.h` |
| `util/` | Bounded queues, atomic file writes, thread naming, COM apartments | `BoundedQueue`, `AtomicWrite`, `Worker`, `thread_utils.h` |

Two of these deserve a note because their placement is load-bearing:

- **`gpu/` is separate from `capture/` on purpose.** Adapter selection has to happen
  *before* a capture device exists, because on a MUX-less laptop the display is wired
  to the iGPU and a device created on the wrong adapter makes DDA return black with
  `S_OK` (SPEC.md §5.1). `GpuTopology` resolves HMONITOR → `IDXGIOutput` →
  parent `IDXGIAdapter` and the capture device is created on *that* adapter.
- **`mux/` has exactly one writer.** The `AVFormatContext` is touched from the `fc-mux`
  thread and nowhere else (SPEC.md §10.1). Every other stage hands it packets through
  a queue. This is what makes a mid-recording device rebuild survivable: the muxer
  never knew there was a device.

---

## 4. Data flow

### 4.1 Video

```
 fc-capture                 fc-venc                       fc-mux
┌───────────┐  encode_queue ┌────────────────────────┐ mux_queue ┌──────────┐
│ WGC / DDA │──────────────►│ NV12 convert (D3D11 CS)│──────────►│ Muxer    │──► disk
│  acquire  │  cap 8        │ → h264_nvenc/amf/x264  │  cap 64   │ (sole    │
│  + pace   │  DropOldest   │ → drain packets        │  Block    │  writer) │
└─────┬─────┘               └────────────────────────┘           └──────────┘
      │  preview dispatch (same source texture, before release)
      ▼
 fc-preview ──► PreviewRing (named SHM, 3 slots) ──► GUI QImage
```

Four things about this diagram are decisions rather than layout:

1. **The colour conversion runs on `fc-venc`, not on its own thread.** SPEC.md §12
   names a `convert` thread; see §9.1 for why there isn't one.
2. **`encode_queue` drops the oldest frame; `mux_queue` blocks.** A dropped frame is a
   one-frame visual glitch. A dropped *packet* is a corrupt stream. The policies are
   `QueuePolicy::DropOldest` and `QueuePolicy::Block` respectively, declared at
   `video_pipeline.cpp:189`.
3. **Both queues are bounded** (8 and 64). Bounded is the mechanism that makes
   backpressure observable: the ladder in §6 reads occupancy, and under `test_slow_disk`
   the engine sheds 183 of 300 frames and still writes a valid file rather than growing
   a queue until it OOMs.
4. **The preview dispatch happens on the capture thread**, off the live source texture
   before it is released, because that is the only place the texture is valid. The
   2 MB readback `memcpy` does *not* — it is on `fc-preview` — because CLAUDE.md hard
   rule 4 exists so per-frame costs do not accumulate on the capture thread. Measured
   cost to the capture thread: **0.153 ms median on the Radeon 780M, 0.049 ms on the
   RTX 4050**, against §15.2's 0.2 ms budget.

### 4.2 Audio — Tier A (always on)

```
 fc-audio (MMCSS Pro Audio)         fc-aenc            fc-mux
┌──────────────────────┐   queue   ┌──────────────┐   mux_queue
│ WASAPI loopback      │──────────►│ AAC encode   │──────────────► Muxer
│ + device timestamps  │  cap 64   │ (libavcodec) │
└──────────┬───────────┘  Block    └──────────────┘
           │
 fc-silence ─ ticks the timeline when the endpoint says nothing
```

**The silence generator is not an optimisation.** WASAPI loopback emits *nothing* when
no audio is playing — not silence, nothing. Without `fc-silence` ticking
`AudioTimeline` through those gaps you get 22 minutes of audio in a 30-minute file and
everything after the first quiet passage is desynced (SPEC.md §8.2). `AudioTimeline`
reconciles the endpoint's own frame counter against the shared QPC epoch and injects
exactly the silence the gap accounts for.

`DriftCompensator` handles the second clock problem: the endpoint's nominal 48 kHz is
not the QPC's 48 kHz. Resampling corrections are soft up to a band and hard beyond it;
measured over a real-device pause/resume cycle, worst drift **+9 µs** against §8.4's
40,000 µs hard band, with 0 soft and 0 hard resyncs.

### 4.3 Audio — Tier B (opt-in, MKV only)

Per-application capture, up to six tracks. `AppAudioTracks` polls at 2 Hz on
`fc-atracks` and attaches a process-loopback client per target; each track then gets
its **own** `fc-ploop`, `fc-asil` and `fc-aenc`. At the six-track maximum a recording
carries **eleven threads a Tier A recording does not have.**

The per-track `fc-asil` is the non-obvious part, and it is deliberate: `request_silence`
pushes onto the track's own `Block`-policy queue, so a track whose encoder has wedged
stops accepting ticks once that queue fills. On a *shared* ticker that would block every
other track's tick behind it — six timelines stopping because one application's encoder
is stuck. Tracks are silence-padded from `t0` and never offset.

An application that exits mid-recording leaves its track padded with silence to the end
of the file, not truncated: measured **12.010 s against the system mix's 12.010 s**, with
1500 Hz energy 0.0433 before the target exited and 0.000000 after.

Multi-track on MP4 is refused at three independent layers — `VideoPipeline::start`, the
`configure` IPC handler, and `Muxer::open` — with `MULTITRACK_REQUIRES_MKV` (3021).

### 4.4 Nothing else crosses the IPC boundary

The control channel carries JSON: commands, events, stats, health. The preview channel
carries downscaled BGRA. **No frame, packet or audio buffer at recording resolution ever
reaches the GUI.** The whole three-slot preview ring (6.2 MB) is smaller than a single
1080p BGRA frame (8.3 MB), which is the cheapest way to state the invariant.

---

## 5. Threading model

Every thread is named via `SetThreadDescription` — a minidump with unnamed threads is a
minidump you cannot read. The names below are the literal strings.

| Thread | Priority | Responsibility | Blocking? |
|---|---|---|---|
| `capture` | ABOVE_NORMAL | The backend's own thread. WGC: owns the WinRT objects and sleeps; frames arrive on a system callback thread. DDA: the acquire loop | **No** |
| `fc-capture` | NORMAL | Takes frames from the backend, copies them into the staging ring, dispatches the preview | **No** |
| `fc-venc` | NORMAL | NV12 compute dispatch, encode submit, packet drain | **No** |
| `fc-audio` | MMCSS `Pro Audio`, `AVRT_PRIORITY_CRITICAL` | WASAPI event loop (Tier A) | **No** |
| `fc-silence` | NORMAL | Silence injection watchdog, track 0 | Yes (timed wait) |
| `fc-aenc` | NORMAL | AAC encode, track 0 | No |
| `fc-mux` | NORMAL | Sole `AVFormatContext` owner, disk I/O | Yes (disk) |
| `fc-preview` | BELOW_NORMAL | §15.2 readback + publish to the ring | Yes |
| `fc-atracks` | NORMAL | Tier B: 2 Hz target poll, attach/detach | Yes |
| `fc-asil`*N* | NORMAL | Tier B: one silence watchdog **per track** | Yes (timed wait) |
| `fc-ploop`*N* | MMCSS `Pro Audio`, `AVRT_PRIORITY_CRITICAL` | Tier B: one process-loopback loop per target | **No** |
| `fc-aenc`*N* | NORMAL | Tier B: AAC encode per track | No |
| `fc-session-watch` | NORMAL | Device/topology poll at 2 Hz; requests rebuilds | Yes |
| `fc-watchdog` | NORMAL | Health metrics and the ladder, at 4 Hz | Yes |
| `fc-ipc` | NORMAL | Named-pipe RPC read loop | Yes |
| `fc-heartbeat` | NORMAL | §3.1's bidirectional heartbeat | Yes |
| `fc-session` | NORMAL | Message-only window for `WM_QUERYENDSESSION` | Yes |
| `fc-stats` | NORMAL | Periodic `stats` event emission | Yes |

**Priorities here are what the code sets, and they differ from SPEC.md §12's.** Only four
threads set one: `capture`, `fc-audio`, `fc-ploop` and `fc-preview`. Everything else runs at
the default, including `fc-capture` and `fc-mux`. See §9.2.

**The rules that make this safe:**

- Inter-stage transport is a **bounded** queue with an explicit, documented drop
  policy. Video drops oldest; **audio never drops** — an audio drop is audible and
  desyncs the stream, so on audio pressure the engine degrades *video* instead.
- **No mutex is held across a disk write.** One lock does span D3D calls:
  `gpu::ScopedDeviceLock`, D3D's own critical section, around each compute bind-and-dispatch
  sequence, because `fc-capture` and `fc-venc` share one immediate context.
- **Pipeline threads are joined with a deadline**, after which the shutdown escalates and
  logs; BUG-058 is what that costs (§8). The exceptions are `WgcCapture::stop`,
  `DdaCapture::stop` and `LoopbackCapture::stop`, which join without one.

---

## 6. State machines

### 6.1 Recording state (`RecordingState`, carried by `state_changed`)

```
        ┌──────────────── stop_record ────────────────┐
        │                                             │
        ▼        start_record      (started)          │
     ┌──────┐ ──────────────► ┌──────────┐ ──────► ┌───────────┐
     │ Idle │                 │ Starting │         │ Recording │
     └──────┘ ◄───────────┐   └────┬─────┘         └─────┬─────┘
        ▲                 │        │ fail            ▲   │ pause_record
        │                 │        ▼                 │   ▼
        │            ┌──────────┐  │            ┌────────────┐
        └────────────│ Stopping │◄─┴────────────│   Paused   │
          finalized  └──────────┘   stop_record └────────────┘
                          ▲
                          │ unrecoverable
                     ┌─────────┐
                     │ Faulted │
                     └─────────┘
```

`Paused` is a *state*, not an event — §15.1 is explicit about it, because a paused
recording that renders like a running one loses footage silently. `Stopping` can be
entered from `Paused` directly, and stopping while paused still yields a valid file.

### 6.2 Degradation ladder (`HealthMonitor`, SPEC.md §13)

A rolling 3-second window. Steps are automatic, logged, and surfaced in the GUI status
bar. Recovery is hysteretic — 30 s of clean operation before stepping back up, to stop
oscillation.

| Rung | Trigger | Action | Available on hardware? |
|---|---|---|---|
| 0 | Nominal | — | — |
| 1 | Encoder queue > 60% for 3 s | Lower encoder preset one step | **No** — see below |
| 2 | Encoder queue > 80% | CQP 20 → 24 | **Software path only** |
| 3 | Frame drops > 5% sustained | Halve capture rate to 30 fps, CFR timeline kept intact with duplicates | Yes |
| 4 | HW encoder init failure, or `DEVICE_REMOVED` ×3 in 60 s | Migrate to the alternate GPU (§5.4) | Yes |
| 5 | All HW encoders unavailable | `libx264 superfast` | Yes |
| 6 | Disk write P99 > 500 ms, or < 2 GB free | Warn; stop and finalize cleanly below 500 MB | Yes |
| 7 | Unrecoverable capture failure | Stop capture, **finalize the file successfully**, report the cause | Yes |

**Rungs 1 and 2 cannot be carried out through libavcodec on the hardware encoders.**
Measured against the FFmpeg n8.1.2 sources this build links: `h264_nvenc` reconfigures
only bitrate fields and only when rate control is not CONSTQP — and §9 makes CQP the
default — while `h264_amf` sets every property once at init. `libx264` can change QP, so
rung 2 is real on the software path alone. The ladder still *computes* both decisions
and logs the gap, so nothing is silent, but on hardware degradation steps from nominal
straight to rung 3. This is CLAUDE.md §9's second open decision and BUG-024.

**Rung 7 is the point of the whole ladder.** The recording never dies with an unusable
file.

### 6.3 Device loss and migration (SPEC.md §5.4)

`DeviceWatcher` polls topology and collects device-error reports. On a fault:

```
fault reported ──► coalesce within kReportSettleNs ──► teardown ──► discovery
                                                                        │
        one continuous file  ◄── capture ◄── pipeline ◄── device ◄───────┘
```

Every migration logs a phase breakdown. Measured on Release: teardown 0.07 ms,
discovery 3.8 ms, device 47.4 ms, pipeline 39.2 ms, capture 11.4 ms — **102–133 ms**
end to end against §5.4's 350 ms budget.

`kReportSettleNs` exists because reports arriving *just after* an acknowledgement
describe the device stack that was already replaced; without it one burst of failures
produced two rebuilds in 6 of 22 runs (BUG-035). After: 0 failures in 20 runs.

**A cross-adapter migration is refused**, with `GPU_MIGRATION_FAILED`, and the
pre-refusal file still finalizes playable. Whether that is the right product is open
question 3 in `docs/ACCEPTANCE.md`; a single continuous file across two vendors is not
achievable, so the choice is between a loud segment boundary and a refusal.

### 6.4 Finalization (SPEC.md §10.3/§10.4)

MP4 is written **fragmented** during recording and losslessly remuxed to progressive on
a clean stop. Progressive-during-recording means a crash yields an unplayable brick;
fragmented means a killed process loses **478–495 ms** and the rest decodes.

On stop: flush → remux (MP4 only) → validate → swap. Each phase emits
`finalize_progress`, and the GUI's floating control closes on `recording_finalized`
with `valid: true` **and on nothing else** — a file that fails validation leaves the
control on screen saying so. MKV reports `['validating', 'done']`; MP4 reports
`['flushing', 'remuxing', 'validating', 'swapping', 'done']`. The asymmetry is the
assertion: MKV has no remux, so an MKV reporting one would be a progress bar inventing
work.

---

## 7. The GUI

PySide6, control plane only. `mypy --strict` and `ruff` clean.

| Module | Owns |
|---|---|
| `main_window.py` | The OBS-inspired layout of §16.2 |
| `preview.py` | `QImage` wrapped over the SHM ring. No copy, no numpy |
| `engine.py` | Spawn, Job Object, heartbeat, lifetime |
| `ipc/` | The client half of the protocol |
| `overlay/` | The recording pill, elapsed timer, toasts, placement, and `WDA_EXCLUDEFROMCAPTURE` |
| `settings/` | The settings dialog and the hotkey editor |
| `hotkeys.py` | `RegisterHotKey`, the virtual-key table, conflict state |
| `recovery.py` | The GUI half of §10.4 |
| `diagnostics.py` | Log viewer, topology dialog |
| `theme/` | `theme_dark.qss` |

Two invariants worth naming:

- **`SetWindowDisplayAffinity` appears in exactly one module** (`overlay/exclusion.py`),
  and `WDA_MONITOR` is a banned pattern in `scripts/lint.ps1`. The two constants are one
  hex digit apart and the wrong one paints a black rectangle into the capture where the
  overlay was — measured, `WDA_MONITOR` gives mean luma 0.0 where the correct constant
  gives 255.0 with the overlay invisible.
- **`stop_record` is issued asynchronously** on a bounded command queue. A synchronous
  stop blocks the Qt event loop for the whole of a finalization, which stops repaints
  and stops `WM_HOTKEY` being pumped. Measured: 4 GUI-thread ticks during a real MKV
  stop, where the synchronous form gives zero by construction.

---

## 8. Known architectural hole: thread lifetime under a wedged driver

**BUG-058 is open and Critical.** `VideoPipeline::rebuild_device` joins `fc-venc` with a
30 s timeout and, on timeout, **abandons the thread and carries on**. The abandoned
thread keeps running against a torn-down encoder, which leaves two writers on one muxer
— and the capture thread then stalled for 25 minutes. A 1800-second chaos recording
produced a valid file containing **262 seconds of video**.

The prime directive held. 85% of the content did not.

This is a design question, not a patch: the options — wait longer, refuse the rebuild,
or tear the session down and let §10.4's recovery own the file — are different products.
It is the owner's decision, and it is listed as such in the state notes for M10. Until
it is made, **read the chaos tier's green as the floor it asserts, not as a report card.**

---

## 9. Where this diverges from SPEC.md

Stated rather than absorbed, because a spec and a tree that quietly disagree are worse
than either being wrong.

**9.1 There is no `convert` thread.** SPEC.md §12 lists `convert` (NORMAL, no blocking)
as a stage between capture and encode. In the tree the D3D11 compute dispatch runs on
`fc-venc`, immediately before the encode submit for the same frame. The reason is the
frame-slot lifetime: a slot is unavailable until the venc thread has finished converting
it, so a separate thread would add a hand-off and a second bounded queue to buy
parallelism between two stages that are already serialised by the encoder's input
requirement. No measurement says the split would help. **§12's table should lose the row
or the code should gain the thread** — owner's call.

**9.2 Threads and priorities differ from §12.** `fc-heartbeat` (§3.1's heartbeat),
`fc-session` (the OS-shutdown window), `fc-session-watch` (device polling) and `fc-stats`
(periodic `stats` events) are not in its table; none touches media. §12 also asks for MMCSS
`Capture` on capture and BELOW_NORMAL on mux, and neither is implemented. `fc-preview` *was* also missing and
was added to §12 by the owner on 2026-08-06.

**9.3 There is no `xfer` thread.** SPEC.md §12 lists one for cross-adapter staging
"only if §5.3 active". Cross-adapter migration is currently refused (§6.3), so §5.3 is
never active and the thread would be dead code — which CLAUDE.md §7 forbids scaffolding.
It arrives with the decision on open question 3, if that decision keeps the feature.

**9.4 `installer/` is empty and there is no updater.** The licence that
blocked SPEC.md §21's packaging is settled (GPL-2.0-or-later). §21.3's update check needs
network, which CLAUDE.md hard rule 6 bans; that owner decision is still open.
