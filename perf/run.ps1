#Requires -Version 5.1
<#
.SYNOPSIS
    Reruns the automatable profiling scenarios and rebuilds the results table.

.DESCRIPTION
    Takes about 1 h 50 min for everything. Leave the machine alone, unlocked and on AC. It
    shows a full-screen pattern and plays quiet beeps; Escape closes the pattern.

    E and F need a game started by hand and are not here (perf/PLAN.md).

.EXAMPLE
    .\perf\run.ps1                        # all scenarios, three runs each; I once
    .\perf\run.ps1 -Scenarios D,Dtrace    # only these
    .\perf\run.ps1 -Quick                 # about five minutes: checks the harness only
#>
[CmdletBinding()]
param([string[]]$Scenarios = @(), [int]$Runs = 3, [switch]$Quick)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = Join-Path $env:LOCALAPPDATA 'FrameCapture\tools\guivenv\Scripts\python.exe'
$run = Join-Path $PSScriptRoot 'run.py'
$results = Join-Path $PSScriptRoot $(if ($Quick) { 'results\quick' } else { 'results' })
$common = @('--results', $results) + $(if ($Quick) { '--quick' })

if ($Scenarios) {
    & $python $run @common --scenarios ($Scenarios -join ',') --runs $Runs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    & $python $run @common --scenarios round --runs $Runs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $python $run @common --scenarios H --runs $Runs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if (-not $Quick) {
        & $python $run @common --scenarios I --runs 1
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}
& $python (Join-Path $PSScriptRoot 'analyze.py') $results
exit $LASTEXITCODE
