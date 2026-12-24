#Requires -Version 5.1
<#
.SYNOPSIS
    Installs a double-clickable FrameCapture for this user, from an existing build.

.DESCRIPTION
    One click on the shortcut starts everything: the GUI, which spawns and owns the engine
    (SPEC.md §3.1). No terminal, no console window, no administrator rights.

    **The engine is copied out of the build tree, and that is the point.** Norton 360
    sandboxes an unsigned executable it has not seen before for about 25 seconds, and it
    recognises a file by its contents -- so pointing the shortcut at `build\...\bin` would
    earn a new scan after every rebuild. The copy only changes when this script is re-run
    against a different build. See docs/BUILD.md §6.

    This is a developer's per-user install, not SPEC.md §21.3's installer. It needs this
    checkout and its GUI venv to stay where they are, and it is not a distributable: that
    is blocked on the licence decision (CLAUDE.md §9).

.EXAMPLE
    .\scripts\install-local.ps1
    .\scripts\install-local.ps1 -NoDesktop
    .\scripts\install-local.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [ValidateSet('windows-msvc-release', 'windows-msvc-relwithdebinfo')]
    [string]$Preset = 'windows-msvc-release',

    # Start Menu entry only.
    [switch]$NoDesktop,

    # Removes the copied engine and the shortcuts. Never touches config, logs or recordings.
    [switch]$Uninstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\FrameCapture'
$engine = Join-Path $installDir 'framecapture-engine.exe'
$desktopLink = Join-Path ([Environment]::GetFolderPath('Desktop')) 'FrameCapture.lnk'
$startLink = Join-Path ([Environment]::GetFolderPath('Programs')) 'FrameCapture.lnk'

# Named rather than globbed for removal, so uninstall can only delete what install wrote.
$payload = @(
    'framecapture-engine.exe', 'avcodec-62.dll', 'avformat-62.dll', 'avutil-60.dll', 'swresample-6.dll',
    'libx264-164.dll', 'fmt.dll', 'spdlog.dll', 'tomlplusplus-3.dll'
)

# Replacing or deleting an engine mid-recording would cost the user that recording.
$running = Get-Process -Name 'framecapture-engine' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $engine }
if ($running) {
    Write-Error 'FrameCapture is running from the installed copy. Close it, then run this again.'
}

if ($Uninstall) {
    foreach ($link in $desktopLink, $startLink) {
        if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link; Write-Host "removed $link" }
    }
    foreach ($name in $payload + 'framecapture.ico') {
        $path = Join-Path $installDir $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
    }
    if ((Test-Path -LiteralPath $installDir) -and -not (Get-ChildItem -LiteralPath $installDir -Force)) {
        Remove-Item -LiteralPath $installDir
    }
    Write-Host 'Uninstalled. Settings, logs and recordings were not touched.'
    exit 0
}

$source = Join-Path $repoRoot "build\$Preset\bin"
$missing = @($payload | Where-Object { -not (Test-Path -LiteralPath (Join-Path $source $_)) })
if ($missing) {
    Write-Error "Not built: $($missing -join ', ') missing from $source. Run: cmake --build --preset $Preset --parallel"
}

# pythonw, not python: python.exe opens a console window beside the application.
$pythonw = Join-Path $env:LOCALAPPDATA 'FrameCapture\tools\guivenv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Error "No GUI venv at $pythonw. Run .\scripts\bootstrap.ps1 first."
}

New-Item -ItemType Directory -Force -Path $installDir | Out-Null
$copied = 0
foreach ($name in $payload) {
    $from = Join-Path $source $name
    $to = Join-Path $installDir $name
    # Compared by content: rewriting an identical file is what invites another scan.
    if ((Test-Path -LiteralPath $to) -and
        (Get-FileHash -LiteralPath $from).Hash -eq (Get-FileHash -LiteralPath $to).Hash) {
        continue
    }
    Copy-Item -LiteralPath $from -Destination $to -Force
    $copied++
}
$icon = Join-Path $installDir 'framecapture.ico'
Copy-Item -LiteralPath (Join-Path $repoRoot 'gui\framecapture_gui\resources\framecapture.ico') -Destination $icon -Force

$shell = New-Object -ComObject WScript.Shell
$links = @($startLink)
if (-not $NoDesktop) { $links += $desktopLink }
foreach ($link in $links) {
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = $pythonw
    # `--engine` pins the installed copy; without it the GUI searches the build tree.
    $shortcut.Arguments = "-m framecapture_gui --engine `"$engine`""
    $shortcut.WorkingDirectory = $installDir
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = 'FrameCapture screen recorder'
    $shortcut.Save()
    Write-Host "shortcut  : $link"
}
Write-Host "engine    : $engine ($copied of $($payload.Count) files changed)"
exit 0
