# Contributing

SPEC.md §22 asks this file for "code style, PR checklist, commit convention". Those are
§§3–5 below. §§1–2 come first because they are what the style is *for*.

`CLAUDE.md` is the working agreement for this repository and this file does not replace
it. Where the two overlap, `CLAUDE.md` is authoritative on *how we work* and `docs/SPEC.md`
is authoritative on *what we build*. **When SPEC.md and anything else conflict, SPEC.md
wins and you flag the conflict** rather than resolving it silently.

---

## 1. The prime directive

> **A failure anywhere in the pipeline must still produce a valid, playable output file.**

Only disk-full or file-handle-loss may violate this, and both must be detected
pre-emptively.

This is the sentence to hold a change against. If a change you are making could result in
an unplayable file under any failure mode, **stop and say so before proceeding**. It has
already caught two Critical defects that every other gate passed: BUG-026, and BUG-057 —
in which the engine reported a perfectly valid recording to the user as lost.

And read the corollary, because a green test is not the same claim:

> **A green prime-directive assertion is a floor, not a report card.**

The chaos tier currently passes while losing 85% of a recording's content, exactly as
designed — it asserts that a valid file exists and says so. Reading "passed" as "healthy"
is the mistake. See BUG-058.

---

## 2. What counts as done

**A milestone or task is not complete until its named test passes.** "It compiles" and
"it looks right" are not completion. SPEC.md §20 maps every known failure mode to a named
test, and `docs/ACCEPTANCE.md` maps those names to the tests that actually exist — that
mapping is the contract, and it is a merge gate in the same sense `docs/CONFIG.md` is.

Two rules about tests specifically:

- **Verify a regression test by reverting its fix.** A test that has never been red
  proves nothing. Several in this tree were written, passed, and were then found to be
  incapable of failing — M9's first segmentation exit-criterion test among them.
- **Never weaken an assertion because it failed on hardware. Find out why first.** And
  never simulate hardware behaviour to make a test pass. A green test that proves nothing
  is worse than a red one.

**Report measurements, not adjectives.** "Green" is worth less than "worst offset −187 µs
against a 20 ms tolerance, 1800 marks". A number is what the next person compares against
when it changes.

---

## 3. Code style

### C++

- **C++20, MSVC.** `/W4 /permissive- /WX` on `fc_core`. No warning suppressions without a
  comment justifying the specific one.
- **RAII for everything.** `ComPtr` for COM, `unique_ptr` for owned heap, and a
  purpose-built wrapper for every FFmpeg object (`engine/core/ffmpeg/av_raii.h`). **Zero
  raw `new`/`delete`, zero raw owning pointers.**
- **`Result<T, FcError>` for recoverable failures.** Exceptions are for genuinely
  unrecoverable conditions only, and they never cross a thread or IPC boundary.
- **`clang-format`** (LLVM base, 4-space, 120 col). Never hand-format; run
  `.\scripts\lint.ps1 -Fix`.
- **Every thread named** via `SetThreadDescription`. A minidump with unnamed threads is a
  minidump you cannot read.
- **All logic lives in `engine/core/`**, so it is testable without spawning a process.
  `engine/app/main.cpp` is a thin shell. If you are adding logic to `app/`, it belongs in
  `core/`.

### The four hard rules on the hot path

These are not style. Violating one is a failed change.

1. **Never `catch(...)` outside a thread entry point, and never write an empty catch
   block.** A thread entry point annotates its own with `// FC_THREAD_ENTRY`.
2. **Never leave an `HRESULT` unchecked.** Use `FC_HR(expr)`. A bare `hr = foo();` with no
   check is a review-blocking defect — DXGI can return `S_OK` and hand you nothing
   (SPEC.md §5.1).
3. **Never block the capture thread or the audio thread.** No mutex held across a D3D
   call, no disk I/O, no allocation on the hot path, no logging above `TRACE`.
4. **Never use an unbounded queue.** Bounded plus an explicit drop policy is the mechanism
   that makes degradation deliberate. An unbounded queue turns a 200 ms hitch into an OOM.

### Banned patterns

Enforced by clang-tidy and by a grep pass in `scripts/lint.ps1` — do not make CI catch
you:

| Pattern | Why |
|---|---|
| `catch(...)` outside a thread entry | swallows the failure that would have named the bug |
| empty catch block | same, more so |
| `assert` as production error handling | compiled out in Release, which is where it matters |
| `exit()` outside `main` | skips every trailer write |
| raw `new` / `delete` | use a RAII wrapper |
| unchecked `HRESULT` | wrap in `FC_HR()` |
| `GetTickCount` / `GetTickCount64` | not a media clock — QPC only (§7.1) |
| `std::chrono::system_clock` / `time()` | not monotonic |
| `timeBeginPeriod` | degrades the whole system, not just this process |
| unbounded queues | see hard rule 4 |
| per-frame logging at `INFO` or above | see hard rule 3 |
| `WDA_MONITOR` | one hex digit from the right constant, and it paints a **black rectangle** into every capture where the overlay was (§20 row 19) |

`SetWindowDisplayAffinity` may appear in exactly one module.

### Python

- **3.11+, PySide6.** `ruff` + `mypy --strict`. Type hints on everything.
- **Zero media processing in Python.** No numpy frame math, no PIL, no codec calls. The
  GUI wraps a `QImage` over the shared-memory preview buffer and nothing else. **If you
  find yourself importing numpy in `gui/`, stop.**

### Hard non-goals

**Never add microphone, webcam, virtual camera, or any network capability.** These are
non-goals in SPEC.md §0.2, not deferred features. The engine binds no sockets except the
local IPC endpoint, and §25 makes that verifiable by a network sniffer during a full
recording session. If a task seems to require one of these, **stop and ask** — the
updater in §21.3 is exactly such a task, and it is unwritten for exactly this reason.

**Never enable segmentation by default.** Default is `enabled = false`. Always.

**Do not scaffold ahead.** No empty files for future milestones, no stubbed HEVC/AV1
encoders, no Linux backends, no streaming. Half-built structure is worse than no
structure — it looks finished and isn't.

---

## 4. Before you open a PR

Run all of these. Not after being asked.

```powershell
.\scripts\lint.ps1 -Strict
ctest --preset windows-msvc-release -LE gpu --output-on-failure   # CPU tier
ctest --preset windows-msvc-release -L  gpu --output-on-failure   # GPU tier
& "$env:LOCALAPPDATA\FrameCapture\tools\guivenv\Scripts\python.exe" -m pytest gui/tests -q
.\scripts\pr-gates.ps1
```

**Both tiers.** The GPU tier runs on the reference rig — it is not somebody else's job.
Through most of M4 it was described as needing the owner while it was runnable the whole
time, and BUG-019 (a QPC overflow that made the test clock nonsense on any machine up
more than fifteen minutes) sat undetected until it was finally run. **A claimed limitation
is worth one command to check.**

### Running the hardware tier

- Machine **unlocked, awake and doing nothing else** — in particular not `lint.ps1`, whose
  clang-tidy runs 16-way and starves the encoder into `submitted 60, encoded 0`. A locked
  session gives `decoded_frames=1, duration_s=0.017`.
- **Expect audible tones and a full-screen test pattern.** `fc_audio_target` is a real
  WASAPI render client — §8.6's per-application capture is keyed on a process id, so
  there is no way to exercise it without a process actually playing something.
- **Wait on the test's verdict line, not on process exit.** `fc_gpu_tests.exe` has been
  observed printing its result and then never exiting, holding its own binary locked.
  Poll for `[  PASSED  ]` / `[  FAILED  ]`.
- Chaos and soak logs survive at `%TEMP%\framecapture-chaos-logs` and
  `%TEMP%\framecapture-soak-logs` deliberately. **Read them before forming a hypothesis.**

### Gotchas that have cost real time

- **Adding a C++ source file makes the clang-tidy database stale** and lint fails until
  you regenerate it:
  ```powershell
  cmake -B build/tidy -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON --preset windows-msvc-debug
  ```
- **`Copy-Item` preserves the source timestamp.** Restoring a file after a revert check
  leaves MSBuild treating it as older than the object and skipping the rebuild. Touch the
  file before trusting an incremental build — two runs have been made against a stale
  binary and misread as "the fix does not work".
- **Line endings.** The index is LF, the worktree is CRLF. After editing, check
  `git diff --stat` is in the low thousands, not tens of thousands.
- **After any change to `AudioTimeline`, run `FC_LOOPBACK_SECONDS=300`.** BUG-042's first
  attempt passed lint, both tiers, and a 40-second real-endpoint recording — and produced
  76 seconds of audio in a 300-second one.

### What the gates actually check

`scripts/lint.ps1` runs `clang-format --dry-run --Werror`, `clang-tidy`, the banned-pattern
grep, `ruff` and `mypy --strict`. `-Fix` applies the clang-format fixes; `-Strict` makes a
skipped stage fatal, which is what CI uses — a gate that quietly skips is a gate that
reports clean forever.

`scripts/pr-gates.ps1` checks the two things a reviewer reliably forgets:

1. A `LICENSE` file exists. The project is GPL-2.0-or-later.
2. Documentation pairs: a new config key requires `docs/CONFIG.md` **in the same commit**,
   and a new `FcError` requires `docs/ERROR_CODES.md`. Run it with `-SelfTest` after
   reformatting the `KeySpec` table or the `FcError` X-macro; both detectors match a
   *declaration form*, so a reformat can leave them matching nothing and reporting clean
   forever.

### CI

| Workflow | Runner | Runs |
|---|---|---|
| `ci.yml` | hosted `windows-latest` | build + CPU tier + hardware-free pytest, on every PR and push to `main` |
| `gpu.yml` | self-hosted, reference rig, manual only (no runner is registered) | the GPU tier. **No `pull_request` trigger** — a PR from a fork must not run code on somebody's daily driver |
| `soak.yml` | self-hosted, reference rig, manual only | the long forms, via the `FC_*_SECONDS` overrides |

Hosted runners have no real GPU and **will silently pass meaningless tests** (SPEC.md
§20.1). That is the whole reason for the split.

---

## 5. Commits and PRs

**Conventional Commits.** `type(scope): summary`, imperative mood, no trailing period.

```
feat(pipeline): silence-pad per-application tracks from t0
fix(audio): stop the drift reference advancing across a pause
docs(acceptance): record row 14's 30-minute measurement
test(chaos): assert the schedule injected at least one fault
```

Types in use: `feat`, `fix`, `docs`, `test`, `refactor`, `build`, `ci`, `chore`. Scope is
the subsystem directory (`pipeline`, `audio`, `mux`, `gpu`, `gui`, `tests`, …).

The body says *why*, and names the measurement if there is one. A commit message that
says what the diff already says is a wasted one.

### Documentation is not optional

SPEC.md §22 makes all of these merge-gate requirements, not niceties:

- **`docs/ENGINEERING_LOG.md` gets an entry for every non-trivial bug**, in SPEC.md
  §22.1's form: symptom → investigation → root cause → fix → regression test → lesson.
  This is a graded deliverable. An entry is written when a bug is *understood*, not when
  it is closed; an entry whose **Fixed** field is not a date is an open item and its
  named regression test does not exist yet.
- **`CHANGELOG.md`** (Keep a Changelog, semver) for every user-visible change, in
  user-facing voice.
- **A new config key → `docs/CONFIG.md`, same commit.** A new `FcError` →
  `docs/ERROR_CODES.md`, same commit. `pr-gates.ps1` enforces both.
- **A row that gains or loses coverage → `docs/ACCEPTANCE.md`, same commit.**
- Adding a thread, moving a responsibility between subsystems, or changing a queue's
  policy → `docs/ARCHITECTURE.md`. A new measurement → `docs/PERFORMANCE.md`.

### PR checklist

- [ ] The relevant SPEC.md sections were read, and the exit criterion is restated in the
      PR description.
- [ ] Interface first, then the test, then the implementation.
- [ ] `lint.ps1 -Strict` clean.
- [ ] CPU tier green. GPU tier green, **run on the reference rig**, with the count.
- [ ] pytest green, both the hardware-free and the engine-backed halves.
- [ ] `pr-gates.ps1` clean.
- [ ] Every new regression test verified by reverting its fix.
- [ ] Measurements reported as numbers, against the budget they are measured to.
- [ ] **What is unverified, and why**, stated explicitly.
- [ ] Docs updated in the same commit, per the list above.
- [ ] No new `catch(...)`, unchecked `HRESULT`, raw `new`, unbounded queue, or hot-path
      allocation.
- [ ] Conventional Commit messages.

---

## 6. When to stop and ask

CLAUDE.md §9 keeps a list of decisions that are the owner's. Do not guess at any of them,
and add to the list rather than resolving one quietly. **If a spec section is ambiguous or
looks wrong, stop and ask** — guessing at a media-pipeline requirement produces bugs that
only surface in a four-hour soak.

Some things genuinely cannot be verified on the reference rig. Say which, and stop:

- Anything needing a **second machine or a different GPU pair** — including §20 row 12's
  genuine audio-device change, since this rig has one render endpoint.
- Anything **uptime-, thermal- or load-dependent**. BUG-019 only reproduced because the
  machine had been up thirteen hours. Name the condition in the test's comment; a freshly
  booted CI runner will not show it.
- **Long soaks.** §20.1's four-hour run is real time. Give a test an environment override
  and record the measured numbers rather than running the long form every time.

---

## 7. Open, and blocking

Worth knowing before you pick something up. (The licence was here until 2026-12-24. It is
GPL-2.0-or-later, and contributions are accepted under the same terms.)

- **The updater needs network**, which is a hard non-goal (§0.2, and §3 above), while
  SPEC.md §21.3 requires it. Unresolved contradiction; the updater is unwritten.
- **BUG-058's thread lifetime** is a product decision, not a patch. See §1.
