# FrameCapture performance report

Measured 2026-12-24 on the reference laptop. **No fix has been applied.** The only engine
change is timing instrumentation, off unless `FC_PERF_TRACE` is set.

## Verdict

FrameCapture is cheap to run: 0.84% of the CPU while recording, flat memory over 30 minutes,
no A/V drift, and no stage near its time limit. The biggest problem is not speed but
**lost motion: Windows' default 16 ms capture limit, which the engine never changes, costs
11–15% of the pictures in a 60 fps source on this 144 Hz display, while the app reports 0
dropped**. Next come filler frames that show new content up to 0.48 s early, and a pipe mistake
that makes every GUI command wait up to half a second.

**Games were not tested (E and F)**, so the effect of recording on a game's fps is unknown.

## After the fixes (paused 2026-12-24)

Everything below this section describes the app **before** the fixes. All five are written and
measured on branch `perf-fixes`. Old and new took turns, three rounds each, because results
measured hours apart turned out not to be comparable.

| | Before | After |
|---|---|---|
| 60 fps source, 144 Hz display: pictures missing | 20.0, 20.0, 19.9% | 5.3, 1.0, 1.2% |
| 60 fps source, 60 Hz display: pictures missing | 4.0, 4.2, 4.4% | 1.3, 1.5, 1.6% |
| 144 fps source: frames repeated | 19.9, 19.9, 20.0% | 0, 0, 0% |
| Pictures shown before they were captured | 183 of 186 | 0 of 188 |
| Still screen: video ends before the sound by | 573 ms | 2.5 ms |
| Launch to visible window | 4,750 ms | 1,038 ms |
| Click record to response | 1,643 ms | 378 ms |
| Click stop to file, 3 s recording | 1,550 ms | 650 ms |
| Desktop Duplication: frames dropped | 97%, file invalid | 0, file valid |

The cost: GPU 3D use for a 144 fps source rose from 6.6-7.6% to 9.8-10.3%.

**The 0.1% budget is still missed.** What remains is mostly pictures Windows delivers twice: the pacer
added almost no repeats of its own.

The rows about early pictures and the still screen compare runs made hours apart; the rest alternated.
Summaries: `results/ab2_*`, `results/abc_*`, `results/fix1`, `results/probes/clicks_fix3_fix4.txt` and
`results/probes/dda_vblank.txt`.

**Not done yet**

1. The full GPU and CPU test tiers and the engine-backed GUI tests with all five fixes in. Only the
   tests for the changed parts have run.
2. The flaky `AppAudioTracksTest.ATrackFollowsItsExecutableBackWhenTheApplicationReturns`: give it the
   real clock instead of the fixed `kT0`.
3. Push `perf-fixes` and open its pull request, based on `m10-licence-ci-profiling` (PR 1).
4. Games (E and F), and the pacer's remaining 1 to 5%.

## Environment

| | |
|---|---|
| Machine | Lenovo 82XT, Ryzen 7 7840HS (8 cores, 16 threads), 16 GB DDR5-5600 |
| GPUs | Radeon 780M (driver 32.0.11026.1) drives the display, captures and encodes (`h264_amf`). RTX 4050 Laptop (621.47) is unused by the app |
| Display | 1920×1080, 144 Hz, 125% scale, SDR. G60 switched it to 60 Hz |
| Windows | 11 Home 26H2, 26300.10253; hardware GPU scheduling off; AC power, Balanced plan |
| Recording | 60 fps, H.264 CQP 20, MP4, system audio, preview on. App and output on NVMe `D:` |
| Build | Release with symbols, base commit `0d927c9` plus the instrumentation |
| Also running | A third-party antivirus, an on-screen frame-rate overlay, container tools and everyday apps: about 18% CPU before FrameCapture starts |

## Pipeline, with measured times

CPU or GPU milliseconds per item, **p50 / p99** (median of three 2-minute runs, scenario Dtrace).
The limit is 16.67 ms.

```
Windows Graphics Capture ── delivers 51.9 of 60 pictures/s ◄── the bottleneck
      │ callback            0.18 / 0.44
      ▼
fc-capture: copy to ring    CPU 0.18 / 0.42    GPU 0.61 / 1.22
      ├─► preview           0.001 / 0.08
      ▼ encode queue: wait  0.02 / 0.05        depth 1 of 8 at most
fc-venc: BGRA → NV12        CPU 0.03 / 0.06    GPU 0.43 / 0.61
      ▼ pacer: fills 60 slots/s
      AMF submit            0.75 / 8.89        VideoCodec engine 41% busy
      ▼ mux queue: push     0.01 / 0.03        depth 4 of 64 at most
fc-mux: write to disk       0.02 / 0.28        worst single write 44 ms
      ▲
fc-audio ─► fc-aenc: AAC    0.04 / 2.40
```

## Results

Median, with min–max in brackets. Three runs each, except Ddda and I (one). Every metric is in
[`results/summary.csv`](results/summary.csv).

**Scenarios.** A: app closed. B: app open. Bmin: minimised. C: recording a still screen. D:
recording a 60 fps test pattern. Dtrace: D with instrumentation. G60: Dtrace on a 60 Hz display.
Ddda: Dtrace through Desktop Duplication. H: 20 recordings in a row. I: 30 minutes.

G60 replaces G, as agreed in the plan: native resolution at 60 fps is already D.

### Against your budgets

| Budget | Measured | Result |
|---|---|---|
| Dropped + unintended duplicates < 0.1% in D | **22.5%** [21.8–24.1]: 11.3% missing, 11.3% repeated | **FAIL** |
| same, 60 Hz display (G60) | **3.8%** [3.6–4.7]: 1.8% missing, 2.0% repeated | **FAIL** |
| same, 30 minutes (I) | **29.0%**: 14.5% missing, 14.5% repeated | **FAIL** |
| p99 of every stage < 16.67 ms | Worst is AMF submit, 8.89 [8.85–8.91]. One GPU copy could not be timed | **PASS** |
| Whole-machine CPU < 5% | App alone 0.84% [0.83–0.87]. Machine 20.6% in D against 18.3% in A | **PASS** |
| Game fps loss < 5%, 1% low < 10% | Not run | **NOT MEASURED** |
| Private bytes flat after warm-up in H | 382 → 399 MB over 18 recordings, noisy | **UNCLEAR**: about 1 MB each |
| A/V drift < 40 ms over 30 min | 8 ms; two-minute medians stay within 92–107 ms | **PASS**, also under SPEC's 20 ms |
| Handles and threads return to baseline | I: 1,397 → 1,384 handles. **H: 1,089 → 1,224**, same in all three runs | I **PASS**, H **FAIL** |

### Against SPEC.md §25

| Target | Measured | Result |
|---|---|---|
| Capture overhead < 6% of one core | 11.5% [11.4–12.0] | **FAIL** |
| < 4% GPU | 3D engine 8.7% [8.4–8.7], plus VideoCodec 41% | **FAIL** |
| GUI idle CPU < 1% | 1.05% [0.63–3.06] open, 0.66% [0.51–0.75] minimised | Borderline |

The CPU goes to video submit (3.0–3.9% of a core), **AAC encoding (3.4–3.7%)**, Windows and
driver threads (2.0–2.4%) and everything else (about 2%). Source: `probes/threads_*.txt`.

### Resources by scenario

| | B | C | D | Dtrace | G60 | H | I |
|---|---|---|---|---|---|---|---|
| Engine CPU, % of one core | 1.4 | 4.3 | 11.5 | 11.5 | 11.9 | 27.0 | 11.3 |
| Engine private memory, MB | 116 | 365 | 367 | 397 | 397 | 389 | 368 |
| GPU 3D, % | 0.8 | 2.5 | 8.7 | 9.1 | 9.7 | 4.5 | 8.4 |
| GPU VideoCodec, % | – | 22 | 41 | 41 | 41 | 21 | 41 |
| Motion error p95, ms | – | – | 16.7 | 16.7 | 8.1 | – | 16.7 |

H's CPU figure includes 20 encoder start-ups and file validations. Over I, memory grew 0.07 MB a
minute and temperature fell from about 62 to 53 °C (peak 80 °C). The file's own timing is even: 60.0 fps in every run.

### Waiting for the app

| | Median | Range |
|---|---|---|
| Launch to window visible | 4.8 s | 4.6–6.0 |
| Click record to response | 1.7 s | 0.9–2.2 |
| Click stop to file ready, 2 min recording | 2.8 s | 2.8–2.9 |
| Click stop to file ready, 30 min recording | 5.9 s | one run |

## Top 5, by impact

### 1. Windows withholds frames, and the engine does not ask for them

- **Evidence.** The same capture API with no engine around it, on this display
  (`probes/wgc_interval_*.txt`):

  | Source | Default 16 ms | Set to 1 ms |
  |---|---|---|
  | 60 fps | 51.6 and 50.3 /s | 60.1 and 60.0 /s |
  | 144 fps | 48.0 /s | 143.6 /s |

  In Dtrace the engine received 51.9/s. Of 991–1,112 pictures missing per run, 916–1,041 never
  came from Windows (`frames.py`).
- **Root cause.** `GraphicsCaptureSession.MinUpdateInterval` is left at its default. 16 ms does
  not fit 144 Hz's 6.94 ms refresh, so frames arrive every 13.9 or 20.9 ms.
  `wgc_capture.cpp:262-270`, where the session is configured. No counter can see the loss.
- **Fix.** Set it to 1 ms where the property exists. Do it after fix 2, or a 144 fps source will
  cost 144 conversions a second instead of 48.
- **Expected gain.** Missing pictures fall from 11–15% to roughly what the pacer discards. That
  was 1, 2 and 196 pictures in the three runs (up to 2.7%), so **the 0.1% budget may need the
  pacer fix below as well**. The delivery half is measured; the end result is HYPOTHESIS.
- **Effort** small, about 5 lines. **Risk** low; more capture callbacks on fast displays.

### 2. Filler frames show the next picture instead of the last one

- **Evidence.** With a source changing twice a second, 183 of 186 pictures first appeared in the
  fillers *before* their own slot. They were early by up to 483 ms, with run medians of 50–217 ms
  (`frames.py`, `Slow_*`).
- **Root cause.** `encode_one` converts the new picture over the old one
  (`video_pipeline.cpp:473-480`) and only then fills the gap (`:501-503`). SPEC.md §7.2 asks for
  "duplicates of the last frame".
- **Impact.** Content appears early by the length of the still period before it. On slides,
  documents or paused video, the picture runs ahead of the sound. It also makes motion uneven whenever
  a frame is missing, as in finding 1. How early it gets after longer pauses is HYPOTHESIS, but
  the code sets no limit.
- **Fix.** Decide the slot first, submit fillers from the old picture, then convert. Skip
  converting pictures the pacer discards. Repeat the last picture up to the stop time too: in C
  the video ends 573 ms [551–577] before the audio. A 10-second recording made by accident while
  the screen was locked received one frame and failed the app's own validation.
- **Expected gain.** Early content goes to 0 ms. This is a correctness fix, not a speed-up.
- **Effort** small to medium, about 30 lines and a test. **Risk** medium: this is the timing path.

### 3. Every GUI command can wait half a second

- **Evidence.** `get_config`, which does almost no work, took p50 315 ms, p95 488 ms, max 499 ms
  (n = 100). The pipe write alone accounted for p50 314 ms. Blocked writes were released within
  0.06 ms of the engine's next message (`ipc_latency.py`).
- **Root cause.** `client.py:116` opens the pipe as a normal synchronous file. Windows then runs
  one operation at a time on it, so a write waits until the reader thread's pending read
  (`client.py:338`) finishes. That happens on the engine's 500 ms stats tick
  (`engine_service.cpp:28,1169`).
- **Impact.** Launch sends five commands before the window appears and record sends two. Stop,
  pause and heartbeats use the same pipe. That the two heartbeat shutdowns logged on 2026-09-21
  came from this is HYPOTHESIS.
- **Fix.** Open the pipe for overlapped I/O, with separate read and write events. Then show the
  window before starting the engine (`main_window.py:144`).
- **Expected gain.** Up to about 2.5 s off launch, up to 1 s off record and 0.5 s off stop. This is
  the sum of the waits seen in a timed launch and start; HYPOTHESIS until rerun.
- **Effort** medium, about 80 lines in one file. **Risk** medium: all GUI control passes through it.

### 4. The Desktop Duplication fallback does not work

- **Evidence.** One run: 7,828 of 7,924 frames dropped, 0.6 new pictures a second reaching the
  file, frames queued for up to 34 s, and the file **failed the app's own validation** (audio
  121.0 s, video 120.0 s). A separate probe timed a trivial GPU call beside the wait (three runs):

  | Device | p50 | p99 |
  |---|---|---|
  | Shared, as the engine does it | 11.6–12.7 ms | 34–47 ms |
  | Separate | 0.02 ms | 0.06–0.08 ms |

- **Root cause.** `AcquireNextFrame(16 ms)` holds Direct3D's device lock while it waits
  (`dda_capture.cpp:270`). Conversion and encoding share that device and starve.
- **Impact.** Only if you choose DDA in settings, or Windows Graphics Capture is unavailable. The
  engine logged two degradation steps, but it never sends the `degradation_changed` event the GUI
  listens for (`gui/framecapture_gui/engine.py:633`), so there was no warning while recording.
- **Fix.** Give duplication its own device and share the texture. Send the event.
- **Expected gain.** GPU calls return to well under 1 ms, per the probe. Frame rate afterwards is
  HYPOTHESIS.
- **Effort** medium, about 100 lines. **Risk** medium, but limited to the fallback.

### 5. Both GPUs' encoders are re-tested at every start and stop

- **Evidence.** From the preview stopping to the encoder being chosen: 473 ms median [434–498], in
  12 starts. The same step runs again when the preview returns after a stop. Taken from engine log
  timestamps.
- **Root cause.** The results are cached in `GpuTopologyService`, but each `RecordingSession`
  builds its own (`recording_session.cpp:88`), so the cache is always empty.
- **Fix.** Keep one service for the life of the engine and refresh it when an adapter changes.
- **Expected gain.** Most of 0.47 s off record and a similar amount off stop.
- **Effort** small, about 20 lines. **Risk** low to medium: stale results after a GPU change, which
  the device watcher already detects.

### Also found, smaller

| Finding | Evidence |
|---|---|
| **Pacer discards frames that land just inside a used slot, then fills the next one.** Part of the loss at 60 Hz | 45–63 discards of 124–163 missing in G60; `frame_pacer.cpp:138` |
| **Handle leak**, about 7 per recording. Harmless in normal use | About 4 thread handles and 6 ALPC ports per cycle; site not found (`probes/handle_types.txt`) |
| **Checking the file takes about 1.5 s of every stop** | 1,486 ms median [596–1,606], 12 stops |
| **About 1.2 s after the click is not recorded** | 1,186 ms [736–1,188] in D |
| **AAC costs as much CPU as video** | 3.4–3.7% of a core |
| **A unit test crashes intermittently once the PC has been on for over 2 h 26 min.** Not caused by this work | 4 of 25 runs on the untouched commit, 3 of 25 on this one. The test's fixed fake start time (`test_app_audio_tracks.cpp:59`) falls in the past, so it asks for up to hours of silence at once |
| **Stopping an audio track that takes over 2 s to finish may crash the engine.** HYPOTHESIS, from the same test: after the timeout, `stop()` appears to flush an encoder its abandoned thread is still using | `app_audio_tracks.cpp:660-668`, `worker.h:110-129` |

### Suspects from the plan that did not hold

- **Converting surplus frames at 144 Hz:** does not happen today, because Windows never delivers
  them. Fix 1 would make it real, hence the order below.
- **Reading a capture surface after releasing it:** 0 pictures out of order in any run.
- **Disk:** p99 0.28 ms. **Audio drift:** none.

## Suggested order

**2 → 1 → 3 → 5 → 4**, one at a time, rerunning the affected scenarios after each and reverting
anything within run-to-run noise. If fix 1 leaves more than 0.1% missing, the pacer comes next.

## Not measured, and what could mislead

**Not measured**

- **E and F, the game benchmark.** Needs a game you start, and PresentMon, which is not installed.
- **GPU time of the copy into the encoder.** The timer read about 16 ms, which is the gap to the
  next frame rather than the copy, so I discarded it.
- **Time inside the hardware encoder**, and call stacks. The latter need WPR/WPA and admin rights.
- **NVENC and libx264.** This machine's normal path is AMF.

**Threats to validity**

- **The test pattern is not a game.** It is light to draw and always exactly 60 fps.
- **D and Dtrace differ:** 11.3% against 14.4% missing, without overlap. CPU was identical (11.5%)
  and the trace adds 30 MB. The untraced 30-minute run also lost 14.5%, which suggests the loss
  varies by run rather than coming from tracing, but I cannot rule tracing out.
- **Background load** was about 18% CPU, and free memory fell to 75 MB at one point in I.
- **The overlay** hooks every 3D window, including the test pattern.
- **A constant 90 ms audio lag** shows in D. An independent probe puts 110 ms of delay in my test
  tone, so I report only drift. The recorder's own fixed offset is **unknown**.
- **DDA and the 30-minute run** were done once.
- **The first H attempt** was discarded: my script stopped waiting too early. All 20 recordings in
  it had finished. The runs here are a complete repeat.
- **GPU percentages** are Windows' counters, not adjusted for clock speed.

## State of the instrumentation

Release build clean. Lint clean, with `clang-tidy` rerun only on the files changed after its full
pass. CPU tests: 433 of 434, the failure being the existing one above. **The GPU tests have not
been run on this build**: the laptop locked itself, and they need an unlocked screen.

## Rerun it

```powershell
.\perf\run.ps1
```

About 1 h 55 min, unlocked and on AC. One scenario: `.\perf\run.ps1 -Scenarios D`. The probes are
`ipc_latency.py`, `handles.py`, `threads.py` and `frames.py` here, and `fc_perf_wgc_probe`,
`fc_perf_dda_probe` and `fc_perf_audio_probe` in the build folder.
