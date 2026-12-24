# HANDOFF - 2026-12-24, 23:30 IST

State of branch `perf-fixes`. Read [`AGENTS.md`](AGENTS.md) first for commands and rules. Delete this file when the second PR merges.

## 1. Current goal

Finish the performance work: five measured fixes are committed and need full verification, then a pull request. The owner paused here on purpose ("pause for now, save all results").

## 2. Current state

**Git.** Working tree clean apart from this file's own commit. No stashes, no extra worktrees.

| Branch | State |
|---|---|
| `main` (`0d927c9`) | Protected: needs a PR with "Repository gates" and "Build and test" green |
| `m10-licence-ci-profiling` | [PR 1](https://github.com/swaroop-rayker/FrameCapture/pull/1), head `91e6c87`. Gates green, "Build and test" still running when this was written; the previous head `2787c0f` passed both. The local branch is 2 commits behind |
| `perf-fixes` (current) | Pushed as a backup; no PR yet. (`AGENTS.md` still says unpushed.) Cut from `ed950bd`. A trial merge with PR 1's branch has no conflicts |

**The five fixes.** Details are in `docs/ENGINEERING_LOG.md`, results at the top of `perf/REPORT.md`.

| Commit | Bug | Change | Where |
|---|---|---|---|
| `0db65ad` | 059 | Fillers repeat the last picture; still screens are held to the end | `VideoPipeline::Impl::encode_one`, `repeat_picture`, `convert_slot`, `note_unchanged`; `Pacer::hold` |
| `0db65ad` | 061 | Capture limit lifted; a frame that misses its slot takes the next | `wgc_capture.cpp` (`MinUpdateInterval`), `Pacer::decide`, `Pacer::outrunning_grid` |
| `8f0e0c9` | 060 | Overlapped control pipe; engine starts after the first paint | `gui/framecapture_gui/ipc/pipe.py`, `MainWindow._start_engine_once` |
| `8f0e0c9` | 062 | Working encoders remembered for the life of the process | `CapabilityCache` in `gpu_topology.cpp` |
| `57a7fba` | 063 | DDA waits on vblank, not in `AcquireNextFrame`; `degradation_changed` is sent | `dda_capture.cpp`, `EngineService::Impl::stats_loop`, `degradation_message` in `gui/framecapture_gui/engine.py` |

**Verified with the fixes in**

- `FramePacer`, `PauseClock` and pause unit tests; `CfrExactnessTest.A*`; `PauseResumeTest`; `GpuTopologyTest` (26); `DegradationEventTest`.
- Hardware-free pytest: 329 passed, then the 7 tests in `test_degradation_message.py`, added later.
- The new content, pipe and pacer tests were seen failing on the old behaviour.

**Not verified**

- Full CPU tier, GPU tier and engine-backed pytest. The last full runs were *before* the fixes: GPU 201 passed and 1 skipped of 202, CPU 433 of 434.
- `clang-tidy` on `engine/core/ipc/engine_service.cpp` and `tests/integration/test_degradation_event.cpp`. The other changed `.cpp` files are clean.

**Half-finished:** nothing in code. Documentation lags; see step 5.

## 3. Decisions, and dead ends not to repeat

- **`MinUpdateInterval` alone is not enough.** Three runs lost 9%, 2% and 26% of pictures, depending on when the recording started. The pacer rule is what makes it reliable.
- **The pacer rule must stay limited to sources no faster than the grid** (`outrunning_grid`). Applied to every source, it broke the 144, 165 and 240 Hz evenness tests. Do not loosen those tests.
- **Fillers go out as time passes** (`note_unchanged`, every 100 ms of idle), not in one burst at stop. A long still screen could otherwise exceed the 30 s `kFinalizeJoinTimeout`.
- **After a device rebuild there is no "last picture"**, so the first frame is converted before its fillers. This is deliberate.
- **DDA on a separate D3D device** also cures the lock, but needs shared textures. Waiting on vblank measured just as well (0.012 ms) in about 20 lines.
- **`CapabilityCache` stores successes only.** Caching a failure would disable an encoder until restart.
- **SPEC §7.2 was amended** for the pacer rule. The owner has been told and has not objected, but has not explicitly signed it off.
- **Measuring:** alternate old and new engines. Runs hours apart suggested a false regression (14% against 20%). A simulation of the pacer did not match reality and was deleted. The GPU timer around the encoder pool copy is not credible.
- **CI:** use the pinned lint tools, not the runner's LLVM, and not Qt's `offscreen` platform.

## 4. Known issues and blockers

1. **Flaky test:** `AppAudioTracksTest.ATrackFollowsItsExecutableBackWhenTheApplicationReturns` fails or segfaults about 1 run in 7 once uptime passes 8,765 s. It predates this work.
2. **Possible crash (hypothesis), from the same test:** after a 2 s join timeout, `AppAudioTracks::stop` (`app_audio_tracks.cpp:617`) still flushes an encoder that its abandoned thread may be using.
3. **1 to 5% of a 60 fps source is still missing** on the 144 Hz display; the target is 0.1%. The pacer adds almost no repeats (0 to 9 per run), so Windows probably delivers some pictures twice.
4. **Handle leak,** about 7 per recording (thread handles and ALPC ports), site unknown. Measured *before* BUG-062, which may have changed it.
5. **Over SPEC §25:** the engine used 11.5% of one core against 6%. AAC costs as much as video.
6. **BUG-058** (Critical) and the other open decisions in `AGENTS.md` section 1 belong to the owner.
7. **Waiting on the owner:** merging PR 1; a game to benchmark, and permission to download PresentMon.

## 5. Next steps, in order

Use the PowerShell setup in `AGENTS.md` section 2.

- [ ] **1. Merge PR 1's branch in.**
  `git fetch; git merge origin/m10-licence-ci-profiling` (or `origin/main` if PR 1 has merged).
  *Verify:* no conflicts; `scripts/lint.ps1` lists `lintvenv` first in `Find-Tool`.
- [ ] **2. Fix the flaky test.** In `tests/unit/test_app_audio_tracks.cpp:537` replace `kT0` with `fc::timing::qpc_now_ns()` and include `core/timing/qpc_clock.h`. Leave the other uses: those tests supply their own time.
  *Verify:* build, then 50 separate runs of that test pass **with uptime above 8,765 s**. On a freshly booted PC it passes even unfixed.
- [ ] **3. Run every tier,** one at a time, screen unlocked and awake.
  *Expect:* CPU 439 of 439. GPU 207, with only `FinalizeThroughputTest.MeasureAGivenFile` skipped. pytest: 336 hardware-free and 17 engine-backed. Also run `fc_gpu_tests.exe` once as a single process.
- [ ] **4. Run `.\scripts\lint.ps1 -Strict`,** after regenerating `build/tidy` (a test file was added). Not alongside step 3.
- [ ] **5. Bring the docs up to date.**
  - `docs/IPC_PROTOCOL.md`: the `degradation_changed` body (the health fields plus `previous`).
  - `docs/ARCHITECTURE.md`: the DDA vblank wait, filler and pacer behaviour, test counts.
  - `docs/BUILD.md` §4.4: `lint.ps1` now looks in `lintvenv` first.
  - `docs/SPEC.md` §4.3: DDA's wait. `docs/PERFORMANCE.md` and `docs/TESTING.md`: new results.
  - `perf/REPORT.md`: the opening still says "No fix has been applied".
  - `pause_recording` in `gui/framecapture_gui/engine.py`: its docstring's timing argument predates BUG-060.
  *Verify:* `.\scripts\pr-gates.ps1 -BaseRef origin/m10-licence-ci-profiling`.
- [ ] **6. Push the new commits and open the PR** (ask the owner first). Base `m10-licence-ci-profiling`, or `main` once PR 1 has merged. Put the GPU tier result and the before/after table in the body. The owner merges.
- [ ] **7. Refresh the installed copy:** `.\scripts\install-local.ps1`. The desktop icon runs the GUI from this folder with an **older engine**, so it has the GUI fixes but none of the engine ones.
- [ ] **8. Then, separately:**
  - Rerun `perf/handles.py` to see whether the leak survived.
  - Repeat scenario `Dtrace` with the on-screen frame-rate overlay closed, to test the "delivered twice" theory before changing any code.
  - Scenarios E and F with a game.

**Local-only data:** raw per-run measurements under `perf/results/ab*/`, `abc_*/`, `fix1/` and the `*.bin` traces are git-ignored. Their summaries are committed. To rebuild an old engine for comparison, extract the commit with `git archive` and build it in a separate folder.
