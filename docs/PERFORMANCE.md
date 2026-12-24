# Performance

SPEC.md §22 asks this file for "benchmarks on the reference rig, profiling methodology,
per-stage timing budgets".

**Every number here was measured, and every number names the test that produced it.**
Nothing is estimated, extrapolated or inferred from a datasheet. Where a budget in
SPEC.md has *not* been measured, §8 says so by name rather than leaving the absence to
be discovered — CLAUDE.md §6: "report measurements, not adjectives", and a budget with
no measurement behind it is an adjective.

Reproduce any of these with the command in §9.

---

## 1. The reference rig

| | |
|---|---|
| CPU | AMD Ryzen 7 7840HS |
| iGPU | **Radeon 780M** — owns the internal panel (MUX-less chassis) |
| dGPU | **NVIDIA RTX 4050 Laptop** — drives no display here |
| Audio | One render endpoint: "Speakers (Realtek(R) Audio)", 48 kHz 2ch |
| OS | Windows 11 |
| Toolchain | VS Build Tools 2026, MSVC 14.51, Windows SDK 10.0.26100 |

Two properties of this rig shape most of what follows:

- **The display is on the iGPU.** So the capture device is created on the 780M, the
  encode happens there (§5.2's "encode where the pixels live"), and the 4050's numbers
  below are measured on an adapter that is not also compositing a desktop. That is why
  the 4050 has no latency tail and the 780M does.
- **There is one audio endpoint.** Every audio figure is against a real device; none is
  against a second one.

Unless a row says otherwise, figures are on the **Release** preset. Where a figure is
build-dependent it is given for all three presets, and where it is *not* — because the
cost is driver time rather than code time — that is stated, because the agreement is
itself the evidence.

---

## 2. Profiling methodology

Four techniques, each used where it is the honest one.

**GPU timestamp queries, back to back inside one disjoint block.** Used for the preview
dispatch. The first version of that measurement synchronised after *every* dispatch —
`Begin(disjoint)`, dispatch, `End`, spin on `GetData` — which drains the pipeline and
lets the part drop a power state between samples. It reported a median 55% higher than
the truth. Samples are now taken back to back, after 60 warm-up dispatches, and reported
as a distribution rather than a mean.

**PDH counters for load, not assumption.** `SustainedTest` runs a 4K compute stressor and
reads the actual busiest `GPU Engine` utilisation from PDH rather than assuming the
stressor achieved the load it was asked for. A "under 90% load" claim with no counter
behind it measures whatever the machine happened to be doing.

**Decode the output file, do not trust the pipeline's own counters.** Every frame-count,
duration, sync and colour figure is read back out of the finished file with libavcodec,
not from an internal counter. A mis-strided NV12 readback produces a perfectly playable
file that is green with the picture shifted; only reading the content catches it, which
is why `SoftwareEncoderTest` reads the frame-index barcode out of *every* decoded frame.

**Percentiles, not means, wherever a stall would matter.** The cross-adapter probe
reports P99 for exactly this reason: its mean of ~1.2 ms would have cleared a 2.0 ms
budget on a path that stalls 7 ms once every hundred frames — which drops frames at
60 fps. A mean can pass a budget the workload cannot survive.

---

## 3. Per-stage timing budgets

| Stage | Budget (source) | Measured | Test |
|---|---|---|---|
| Preview dispatch, on the capture thread | **< 0.2 ms/frame** (§15.2) | **0.153 ms** median, 780M · **0.049 ms**, RTX 4050 | `PreviewTest.TheDispatchStaysInsideTheBudgetFifteenTwoStates` |
| Preview `offer` cost, capture thread | — | **25–35 µs** mean across runs and presets, worst < 220 µs | same |
| Cross-adapter 1080p transfer | **< 2.0 ms/frame** (§5.2 rule 2) | **P99 6.0–7.5 ms**, median ~1.0 ms → rule 2 correctly does not fire | `gpu::measure_cross_adapter_cost` |
| Device rebuild, end to end | **< 350 ms** (§5.4, row 11) | **102–133 ms** (Debug and Release agree) | `WatchdogRecoveryTest.AnInjectedDeviceLossRebuildsTheSessionWithinTheBudget` |
| Same-adapter rebuild gap in the file | **< 350 ms** (row 11) | **22.2 ms** | `GpuMigrationTest.*` |
| Stall detection → rebuild | **< 500 ms** (row 9) | **75.3–85.6 ms** | `ABackendThatHasDiedIsRebuilt` |
| Live audio endpoint handover gap | **< 200 ms** (§14.1) | **15.2 ms** | `AudioDeviceMigrationTest.ALiveEndpointMigrationKeepsRecordingAndStaysInsideTheGapBudget` |
| Engine exit after GUI kill | **< 6000 ms** (row 13) | **5209 ms** Release · 5713 RelWithDebInfo · 5637 Debug | `OrphanPreventionTest.KillingTheHostLeavesNoEngineAndAFinalizedFile` |
| GUI click acknowledgement | < 16.7 ms (one frame) | stop **0.120 ms**, pause **0.022 ms** | `test_overlay_responsiveness.py` |
| Overlay `paintEvent` | — | mean **0.124 ms**, worst **0.459 ms** over 127 real paints | same |

**The 780M's preview tail is over budget and its median is not.** Across runs the median
sat between 0.153 and 0.168 ms while P99 ranged 0.210–0.779 ms. The long samples are the
compositor taking the part, not the shader taking longer; the assertion is on the median
and says so. The 4050, driving no display, shows no tail at all — 0.048 to 0.052 ms
across every sample.

The rebuild figure agreeing across Debug and Release is the interesting part of that row:
the cost is dominated by driver time, so a build-independent number is what a *correct*
measurement of it looks like. Phase breakdown on Release — teardown 0.07 ms, discovery
3.8 ms, device 47.4 ms, pipeline 39.2 ms, capture 11.4 ms.

---

## 4. Throughput

| Workload | Measured | Test |
|---|---|---|
| 1080p H.264, hardware encode, 780M | **374 fps** | `test_amf_zero_copy` |
| 1080p H.264, hardware encode, RTX 4050 | **366 fps** | same |
| 1080p H.264, `libx264 superfast` + full GPU readback per frame | **119.7 fps**, 0 unreadable barcodes | `SoftwareEncoderTest` |
| MP4 remux, per byte | **1.97 ms/MB (509 MB/s)** for one read plus one write | `FinalizeThroughputTest` |
| MP4 remux, per packet | **8.8 µs** | same |
| MP4 finalize, moov reserved vs `faststart`, 290 MB | 0.72–0.76 s vs 0.78–0.84 s (**~10%**) | same |

**The 374/366 fps figures exist to bound a question, not to advertise a rate.** They are
what makes the AMF zero-copy claim narrow: a host round-trip at that rate would be
~2.3 GB/s of PCIe traffic. What the test proves is that *the engine* hands libavcodec
D3D11 surfaces and never touches system memory. Whether `h264_amf` does an internal
download is not visible through FFmpeg's public API, and CLAUDE.md §9's third open
decision is narrowed to exactly that.

**`ThroughputTest.*` reports the idle ceiling and asserts loosely, by design.** It reads
the real desktop, so on a quiet machine it prints "no frames arrived, this measures
nothing about throughput" rather than a number. Giving it the synthetic fixture would
give it real numbers and change what its published ceiling means — named as a deliberate
gap in `ACCEPTANCE.md`, not folded in quietly.

---

## 5. Sustained recording

`SustainedTest.SixtyFpsIsSustainedUnderHeavyGpuLoadWithFewerThanHalfAPercentDropped`
(gpu), at SPEC.md §20 row 6's full ten minutes (`FC_SUSTAINED_SECONDS=600`):

| | |
|---|---|
| Frames dropped | **0 of 36,000 (0.000%)** against a 0.5% limit |
| Busiest GPU engine | median **99.01%** (min 88.44%, max 100%) over 629 PDH samples |
| Output | valid, 36,000 frames, 600.0 s of video |
| Degradation rung | **0 throughout**, 0 retimes |
| Unloaded control | 40.75% median, nothing dropped |

The control matters as much as the run: without it, a test that quietly failed to load
the GPU would pass identically.

**Under a deliberately stalled disk** (`SlowDiskTest`, row 10), the shape is the
opposite and that is the point — the recording gets *worse* and does not get *lost*:

| | Degradation case | Rung-6 case | Unthrottled control |
|---|---|---|---|
| Write P99 | **312 ms** | **604 ms** | **0.16 ms** |
| Frames shed | 183 of 300 | — | 0 |
| Rung reached | 3 | 6 (no stop requested) | 0 |
| File | **valid**, 195 decodable frames | **valid**, 178 frames | valid |

---

## 6. Timing accuracy

| Quantity | Bound | Measured |
|---|---|---|
| A/V sync, steady state, MKV and MP4 | 20 ms (row 4) | **−187 µs**, over 65 and over 1800 marks |
| A/V sync across three uneven pauses | 20 ms (row 18) | **−0.188 ms** worst, growth −0.188 ms, exactly 420 frames, 0 duplicates |
| Audio drift against the real device clock across a pause | 40,000 µs soft band (§8.4) | **+9 / +8 / +7 µs** (rel / relwithdebinfo / debug), **0 soft and 0 hard resyncs** |
| Per-track sync, 4 tracks, Tier B | 20 ms (row 14) | **−62 µs** worst over 60 marks — 3 samples at 48 kHz, a fixed quantisation rather than an error |
| Tier B across three pauses totalling 3.5 s | 20 ms | **3498 ms** excised, worst per-track offset **−83 µs** |
| MP4 audio head offset (BUG-021) | — | **−21.52 ms** at marks 1–19, mark 0 correct. Bounded, pinned, and open |

The pause figures being *identical across presets* on the synthetic clock and *different*
across presets on the real device clock (382 / 288 / 194 frames fed) is not noise — it is
the reason both cases exist. A supplied clock cannot produce the quantity the second one
measures, and the synthetic case was green on its own for a fortnight while the live path
was corrupting audio.

---

## 7. Memory, handles, and crash cost

**Soak** — `SoakTest.ALongRecordingHoldsFlatMemoryAndHandlesAndStillValidates` (gpu), at
90 s:

| | |
|---|---|
| Working set | 250.4 → **250.9 MB**, grew **0.50 MB** against a 3.08 MB budget |
| Handle count | **1586 → 1587** |
| Frames | 5406 captured and encoded, none dropped, file valid |

The budget is `5 MB/hour × elapsed + 3 MB`, and **the assertion is on total growth, not
on an extrapolated rate.** §20.1's 5 MB/hour is 0.17 MB at 120 s, below the noise; the
tier's first run turned a clean 0.75 MB wobble into "40 MB/hour" by multiplying by 65 and
failed a budget it had not violated. The fitted rate is still *reported*, because it is
the clearest illustration of why it cannot carry the assertion.

**§20.1's four-hour form has not been run.** `FC_SOAK_SECONDS=14400` is one variable
away; what exists today is the mechanism, exercised at 90 s.

**Crash cost** — `CrashRecoveryTest` (gpu), real `TerminateProcess` at t=30 s:

| | MP4 | MKV |
|---|---|---|
| Content lost | **478–495 ms** over five runs (one run lost nothing) | bound 2 s |
| Split into | mux lag at the kill **41 ms** + content beyond it **454 ms** | — |

MKV keeps the wider bound because §10.2 specifies `cluster_time_limit=2000`. MP4's
improvement came from putting `AVFMT_FLAG_FLUSH_PACKETS` where libavformat actually
writes, plus `frag_duration=500ms` to decouple the loss bound from the 2 s GOP (BUG-034).

---

## 8. What is not measured

Stated by name, because §25 lists these as ship criteria and a reader is entitled to know
which of them have a number behind them.

- **Capture overhead as a fraction of one CPU core** (§25: < 6%). **Not measured.** No
  test samples engine process CPU time during a recording. The per-frame costs on the
  capture thread *are* measured (§3), but they do not add up to a process-level figure on
  their own.
- **GPU overhead** (§25: < 4%). **Not measured** as an overhead. `SustainedTest` measures
  total busiest-engine utilisation under a deliberate stressor, which is a different
  quantity.
- **GUI idle CPU** (§25: < 1%). **Not measured.**
- **The four-hour soak** (§20.1, §25). Mechanism exists, run at 90 s. See §7.
- **`test_av_sync` at four hours.** Its decoder holds every sample in memory — 5.5 GB at
  four hours (BUG-018). The soak form needs a streaming onset detector.
- **Warm-cache CI build time.** The cold figure is in `TESTING.md` §5.3; no run has yet
  saved a cache for a second one to use.
- **Whether a larger AVIO buffer would improve the remux's per-byte term.** 509 MB/s for
  a read plus a write is ~1 GB/s of combined cached I/O. Testing it needs a custom
  `avio_alloc_context` — a real change, not an option — so it has not been made on a
  hunch.
- **The `faststart` saving on a file that has left the page cache.** The ~10% in §4 is
  measured on a 290 MB file written seconds earlier, which is entirely in RAM. The
  redundant pass that reserving the moov removes is therefore memory here and real disk
  work on a 1.2 GB recording written over fifteen minutes. **It cannot be demonstrated on
  this rig** — no file that fits in RAM can show it.

An earlier version of the remux note claimed 145 → 319 MB/s, a 2.2× win. That was two
*different* recordings at different sizes; the difference was size and cache, not the
change. It is recorded in BUG-046 rather than quietly corrected, because the arithmetic
was right and the comparison was not.

---

## 9. Reproducing these

CMake and CTest are not on `PATH` on the reference rig; prepend the VS-bundled one:

```powershell
$env:PATH = "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin;$env:PATH"
```

Run the machine **unlocked, awake and otherwise idle** — in particular not alongside
`lint.ps1`, whose clang-tidy runs 16-way and starves the encoder into `submitted 60,
encoded 0`. A locked session gives `decoded_frames=1, duration_s=0.017`. Expect audible
tones and a full-screen test pattern; both are the tests working.

```powershell
# the whole hardware tier
ctest --preset windows-msvc-release -L gpu --output-on-failure

# one case
ctest --preset windows-msvc-release -R SustainedTest --output-on-failure
```

Long-running cases take an environment override so the routine suite stays quick:

| Variable | Test | Default | Exit-criterion value |
|---|---|---|---|
| `FC_SUSTAINED_SECONDS` | `SustainedTest` | 20 | `600` (§20 row 6) |
| `FC_AV_SYNC_SECONDS` | `AvSyncTest` | 65 | `1800` |
| `FC_LOOPBACK_SECONDS` | `LoopbackRecordingTest` | 12 | `1800`, real time |
| `FC_MULTITRACK_SECONDS` | `MultitrackTest` row 14 | 20 | `1800` (synthetic clock — 376 s wall) |
| `FC_AUDIO_DRIFT_MINUTES` | `AudioPathTest` drift run | 30 | — |
| `FC_SOAK_SECONDS` | `SoakTest` | 120 | `14400` (§20.1) |
| `FC_CHAOS_SECONDS` / `FC_CHAOS_SEED` | `ChaosTest` | 30 | `1800` |
| `FC_REMUX_INPUT` | `FinalizeThroughputTest.MeasureAGivenFile` | *(skipped)* | any MP4 |

**After any change to `AudioTimeline`, run `FC_LOOPBACK_SECONDS=300` before calling it
done.** BUG-042's first attempt passed lint, the whole CPU tier, the whole GPU tier and a
40-second real-endpoint recording — and produced **76 seconds of audio in a 300-second
recording**. Five minutes is the shortest run that failed it.
