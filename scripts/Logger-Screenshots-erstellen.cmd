@echo off
rem DA6IT.de Wavelog Offline Logger: Screenshots fuer Doku und Website.
rem Doppelklick genuegt. Es werden nur Demo-Daten in einem eigenen Ordner benutzt.
setlocal
set "SHOTS_SELF=%~f0"
set "SHOTS_ARG=%~1"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:SHOTS_SELF); & ([ScriptBlock]::Create($t.Substring($t.IndexOf('#PS'+'START'))))"
set "SHOTS_RESULT=%ERRORLEVEL%"
if /i not "%SHOTS_ARG%"=="/check" if /i not "%SHOTS_ARG%"=="/ci" pause
exit /b %SHOTS_RESULT%

#PSSTART
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$check = $env:SHOTS_ARG -eq '/check'
$ci = $env:SHOTS_ARG -eq '/ci'
$branches = @('feature/online-services', 'main')
if ($env:SHOTS_BRANCH) { $branches = @($env:SHOTS_BRANCH) }
$target = Join-Path (Split-Path -Parent $env:SHOTS_SELF) 'Logger-Screenshots'
$work = Join-Path ([IO.Path]::GetTempPath()) ('logger-shots-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    New-Item -ItemType Directory -Path $work | Out-Null
    $archive = Join-Path $work 'logger.zip'
    $loaded = ''
    foreach ($branch in $branches) {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/DA6IT/Wavelog-Offline-Logger/archive/refs/heads/$branch.zip" -OutFile $archive
            $loaded = $branch
            break
        } catch {
            Write-Host "Branch $branch nicht ladbar: $($_.Exception.Message)"
        }
    }
    if (-not $loaded) { throw 'Der Logger konnte nicht von GitHub geladen werden.' }
    Write-Host "Logger-Stand: $loaded"
    Expand-Archive -LiteralPath $archive -DestinationPath $work
    $script = Get-ChildItem -LiteralPath $work -Directory | ForEach-Object { Join-Path $_.FullName 'scripts\capture-doc-screenshots.ps1' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $script) { throw 'Das Aufnahme-Skript fehlt im geladenen Stand.' }
    if ($check) {
        & $script -CheckOnly
        exit 0
    }
    Write-Host ''
    Write-Host 'Gleich oeffnet sich der Logger mehrmals mit Demo-Daten.'
    Write-Host 'Bitte Maus und Tastatur in Ruhe lassen, bis hier FERTIG steht.'
    if (-not $ci) { Start-Sleep -Seconds 5 }
    $new = Join-Path $work 'bilder'
    & $script -OutputDirectory $new -WarnClipped 6>&1 | Tee-Object -Variable log
    $log | ForEach-Object { "$_" } | Set-Content -LiteralPath (Join-Path $new 'protokoll.txt') -Encoding UTF8
    if (Test-Path -LiteralPath $target) {
        Move-Item -LiteralPath $target -Destination ($target + '-alt-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
    Copy-Item -LiteralPath $new -Destination $target -Recurse
    Compress-Archive -Path (Join-Path $target '*') -DestinationPath ($target + '.zip') -Force
    $count = @(Get-ChildItem -LiteralPath $target -Recurse -Filter *.png).Count
    Write-Host ''
    Write-Host "FERTIG: $count Bilder in $target"
    if (-not $ci) { Start-Process explorer.exe $target }
    exit 0
} catch {
    Write-Host ''
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
