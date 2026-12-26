param(
    [string]$OutputDirectory = "",
    [switch]$WarnClipped,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $projectRoot "docs\screenshots"
}

$pythonCandidates = @()

if ($env:VIRTUAL_ENV) {
    $pythonCandidates += (Join-Path $env:VIRTUAL_ENV "Scripts\python.exe")
}

$command = Get-Command python -ErrorAction SilentlyContinue
if ($command -and $command.Source -notlike "*WindowsApps*") {
    $pythonCandidates += $command.Source
}

$pythonCandidates += @(
    (Join-Path $env:LOCALAPPDATA "AFU-Tools\WavelogOfflineLogger\runtime\python312\python.exe"),
    (Join-Path $projectRoot "build\embedded\python312\python.exe"),
    (Join-Path $projectRoot "build\doc-python312\python.exe")
)

# The Python of an installed logger has no Pillow of its own; the launcher
# keeps it in the newest app folder.
$appFolder = Get-ChildItem -LiteralPath (Join-Path $env:LOCALAPPDATA "AFU-Tools\WavelogOfflineLogger") -Directory -Filter "app-v*" -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notlike "*-x86" -and (Test-Path -LiteralPath (Join-Path $_.FullName "PIL\__init__.py")) } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($appFolder) {
    $env:PYTHONPATH = $appFolder.FullName
}
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"

$python = $null
foreach ($candidate in ($pythonCandidates | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $candidate)) {
        continue
    }

    # Windows PowerShell turns stderr of a program into an error when "Stop" is set.
    $ErrorActionPreference = "Continue"
    & $candidate -c "import tkinter; from PIL import Image, ImageGrab" 2>$null
    $usable = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if ($usable) {
        $python = $candidate
        break
    }

    Write-Warning "Python-Laufzeit ohne benoetigte Screenshot-Abhaengigkeiten wird uebersprungen: $candidate"
}

if (-not $python) {
    throw "Keine Python-Laufzeit mit tkinter und Pillow gefunden. Aktiviere die Projekt-.venv oder installiere Pillow darin."
}

Write-Host "Screenshot-Python: $python"
if ($CheckOnly) {
    Write-Host "Pruefung in Ordnung, es wurden keine Bilder aufgenommen."
    return
}

Write-Host "Erzeuge vollstaendigen Screenshot-Satz mit isolierten Demo-Daten ..."
$captureArguments = @((Join-Path $PSScriptRoot "capture-doc-screenshots.py"), "--output", $OutputDirectory)
if ($WarnClipped) {
    $captureArguments += "--warn-clipped"
}
$ErrorActionPreference = "Continue"
& $python @captureArguments 2>&1 | ForEach-Object { "$_" }
$captureResult = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($captureResult -ne 0) {
    throw "Screenshot-Aufnahme fehlgeschlagen ($captureResult)."
}

$required = @(
    "qso-logging.png", "qso-logging-english-dark.png", "fast-log.png", "contest-logging.png", "xota.png", "logbook-sync.png",
    "statistics.png", "qsl-card-manager.png", "qsl-recommendations.png", "usage-statistics-notice.png",
    "settings-usage-statistics.png", "cat-setup.png", "cat-flrig.png", "dx-cluster.png", "udp-logging.png",
    "settings-general.png", "settings-wavelog.png", "settings-callbook.png",
    "settings-data-connections.png", "sync-progress-running.png", "sync-progress-complete.png",
    "en/qso-logging.png", "en/fast-log.png", "en/contest-logging.png", "en/xota.png",
    "en/logbook-sync.png", "en/statistics.png", "en/qsl-card-manager.png", "en/qsl-recommendations.png",
    "en/usage-statistics-notice.png", "en/settings-usage-statistics.png",
    "en/cat-setup.png", "en/cat-flrig.png", "en/dx-cluster.png",
    "en/udp-logging.png", "en/settings-general.png", "en/settings-wavelog.png",
    "en/settings-callbook.png", "en/settings-data-connections.png",
    "en/sync-progress-running.png", "en/sync-progress-complete.png",
    "qsl-album-english-dark.png"
)
foreach ($name in @(
    "eqsl-card-viewer.png", "qsl-album.png", "statistics-reach.png", "statistics-awards.png", "statistics-time.png",
    "statistics-signal.png", "statistics-map.png", "settings-station.png", "settings-dx-alarm.png",
    "interfaces-online-logbooks.png", "interfaces-qsl-card-manager.png", "interfaces-wsjtx.png"
)) {
    $required += @($name, "en/$name")
}
$missing = $required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $OutputDirectory $_)) }
if ($missing) {
    throw "Folgende Pflicht-Screenshots fehlen: $($missing -join ', ')"
}

Write-Host "Screenshots vollstaendig: $OutputDirectory"
