# Migration manifest: Claude Code to Google Antigravity

Scanned 2026-12-24 on branch `perf-fixes`. Nothing in `.claude/` was changed.

**Short version:** the only project-level Claude configuration is one permissions file. There are no skills, commands, subagents, hooks, JS workflows, output styles or MCP servers to move. The project's rules are in [`AGENTS.md`](AGENTS.md) and the work in progress is in [`HANDOFF.md`](HANDOFF.md).

| Scanned | Result |
|---|---|
| `.claude/skills/`, `commands/`, `agents/`, `rules/` | absent |
| `.claude/settings.json` | absent |
| `.claude/settings.local.json` | **present**: 25 permission rules, nothing else |
| `workflows/*.js`, `output-styles/` (repo root and `.claude/`) | absent |
| `.mcp.json` | absent |
| `~/.claude.json`, entries for this project | no MCP servers, no allowed tools |
| `~/.claude.json`, user-level `mcpServers` | none |
| `~/.claude/` skills, commands, agents, rules, hooks, output styles | absent |
| `~/.claude/settings.json` | personal model preferences only; no hooks, permissions or environment variables |
| Git hooks | none active |

That file is ignored by this PC's global Git settings and was never committed, so a fresh clone does not contain it.

## 1. Skills & Slash Commands

**None defined.** So there is no use of `$ARGUMENTS` or `$1`, and no missing `description` frontmatter.

Skills that came from Claude itself or from account-level plugins are not part of this project and were not needed for its work. Repeatable procedures here are scripts, which any agent can run: `scripts/lint.ps1`, `scripts/pr-gates.ps1`, `scripts/run-dev.ps1`, `perf/run.ps1`.

## 2. Subagents

**None defined.** There are no agent files, so no `Read`, `Edit`, `Bash` or `WebSearch` references need mapping. `AGENTS.md` and `HANDOFF.md` name no Claude tools.

## 3. Hooks, Permissions & Scripts (Manual Migration Needed)

### Hooks

**None**, at project or user level.

### JS workflows

**None.** `.github/workflows/*.yml` are GitHub Actions and are unaffected by the move:

| File | Trigger | Runs |
|---|---|---|
| `ci.yml` | Pull request; push to `main` | Gates, lint, build, CPU tests, hardware-free pytest |
| `gpu.yml`, `soak.yml` | Manual only | Need a self-hosted runner, which this public repository must not have |

### Permission rules

Source: `.claude/settings.local.json`, `permissions.allow`. There are no `deny` or `ask` rules.

**Trigger:** each rule matches one exact command in one tool. None contains a wildcard, so any change to the command asks again. **Effect:** it runs without a prompt. They are one-off approvals that piled up, not a designed policy.

In the table, `CM;` stands for this prefix, and `cd` means `cd D:\FrameCapture;` comes first:

```powershell
$env:PATH = "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin;$env:PATH";
```

`build` stands for `cmake --build --preset windows-msvc-release --parallel`, and `cpu` for `ctest --preset windows-msvc-release -LE gpu`. All use the PowerShell tool unless marked Bash. The output filter is part of the match.

| # | Allowed command | Output filter |
|---|---|---|
| 1 | Print versions and locations of cmake, ninja, vcpkg, git and python | |
| 2 | HEAD request to `https://github.com`, to test connectivity | |
| 3 | `git clone --filter=blob:none https://github.com/microsoft/vcpkg.git D:\FrameCapture\vcpkg` | |
| 4 | `D:\FrameCapture\vcpkg\bootstrap-vcpkg.bat -disableMetrics` | |
| 5 | `Get-CimInstance Win32_Process -Filter "Name='fc_tests.exe'"` | |
| 6 | **Bash:** `python -` | |
| 7 | **Bash:** `cmake --build --preset windows-msvc-release --target fc_core --parallel` | |
| 8 | Same as 7, in PowerShell | |
| 9 | `CM;` same as 7 | last 50 lines |
| 10 | `CM; build` | lines matching `error\|Error`, first 30 |
| 11 | `CM; build` | last 15 lines |
| 12 | `CM; build` | `error\|warning`, first 20 |
| 13 | `CM; build` | `error`, first 25 |
| 14 | `CM; build` | `error`, first 20 |
| 15 | `fc_tests.exe --gtest_brief=1` with `FC_AUDIO_DRIFT_MINUTES=1` | last 25 lines |
| 16 | `CM; cpu` | last 20 lines |
| 17 | `CM; cpu` | last 10 lines |
| 18 | `cd CM;` regenerate the clang-tidy database in `build/tidy` | last 5 lines |
| 19 | `cd CM; build`, then `cpu` | `error`, first 15; last 8 lines |
| 20 | `cd CM;` build and CPU tests for the debug and relwithdebinfo presets, with `FC_AUDIO_DRIFT_MINUTES=5` | `error`, first 5; pass/fail summary, first 6 |
| 21 | `cd CM; build`, then `scripts\lint.ps1` | `error`, first 10; last 6 lines |
| 22 | `cd CM; cpu` with `FC_AUDIO_DRIFT_MINUTES` cleared | pass/fail summary, first 6 |
| 23 | `cd CM; build`, `scripts\lint.ps1`, then `cpu` | `error`, first 10; last 4 lines; summary, first 5 |
| 24 | Same as 20, with a shorter summary pattern | `error`, first 5; summary, first 5 |
| 25 | `cd CM; build` | `error`, first 20 |

**Do not recreate rule 6.** `python -` runs whatever is piped into it, so it approves any code at all.

### Suggested Antigravity rules

Not a conversion: a small policy covering what the 25 rules were used for. Untested in Antigravity. According to its documentation, rules are `command(prefix)` in Allow, Ask or Deny lists, checked in the order Deny, Ask, Allow, and an unlisted command asks.

| List | Rules |
|---|---|
| Allow | `command(cmake)`, `command(ctest)`, `command(git status)`, `command(git diff)`, `command(git log)` |
| Ask | `command(git push)`, `command(git commit)`, `command(gh)` |
| Deny | `command(git push --force)`, `command(git reset --hard)` |

- A command that sets `$env:PATH` first may still prompt, because more than `cmake` is being run. Having CMake on `PATH` before starting Antigravity avoids that.
- **Check the terminal sandbox.** Antigravity documents presets that limit commands to the workspace and temporary folders. This project also needs `%LOCALAPPDATA%\FrameCapture` (both Python environments, the config and the logs), the Visual Studio tools, and the real GPU, screen and audio device. Expect builds, lint or GPU tests to fail for that reason, not because of the code, until it is allowed.

### App features with no file to migrate

| Claude feature in use | What it did | Replacement |
|---|---|---|
| Auto-memory | Five notes about this project | Lasting facts are in `AGENTS.md`, current state in `HANDOFF.md` |
| Pull request watching | Reported failed checks on PR 1 so they could be fixed | Check the PR page, or `gh pr checks 1` |
| Background command notifications | Said when long test runs finished | The GPU tests take about 15 minutes, so run them where that is allowed |

## 4. MCP Servers

**None configured for this project**, so there are no transports, commands, environment variable names or `${VAR}` placeholders to carry over.

Connectors attached to the owner's Claude account are personal, were not used by this project, and are deliberately not listed in this public file. If a server is ever needed, Antigravity documents `.agents/mcp_config.json` for one workspace and `~/.gemini/config/mcp_config.json` for all.

The build, tests and GUI need no secrets. Optional variables are listed by name in `AGENTS.md` section 2. GitHub access uses the `gh` command's own login.

## Checklist

- [ ] Open the repository in Antigravity and confirm it loads `AGENTS.md`.
- [ ] Add the permission rules you want from section 3.
- [ ] Run `ctest --preset windows-msvc-release -LE gpu` to prove the sandbox and paths work.
- [ ] Run one GPU test: `fc_gpu_tests.exe --gtest_filter=CfrExactnessTest.*`.
- [ ] Continue from `HANDOFF.md` section 5.
- [ ] Delete `CLAUDE.md` and `.claude/` once nothing uses them.

Antigravity documentation used, read through a search summary on 2026-12-24: [permissions](https://antigravity.google/docs/permissions), [agent settings](https://www.antigravity.google/docs/agent-settings), [MCP](https://antigravity.google/docs/mcp), [rules](https://antigravity.google/docs/rules).
