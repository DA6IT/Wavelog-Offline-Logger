# Starts the finished EXE once and fails unless the app window really opens.
# Unit tests run from the source tree and cannot see a module that is missing
# in the EXE (v1.0.0 shipped without cabrillo.py and did not start at all).
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Exe,
    [Parameter(Mandatory)][string]$PythonDirectory,
    [ValidateSet('x64', 'x86')][string]$Arch = 'x64',
    [int]$TimeoutSeconds = 120
)

$ErrorActionPreference = 'Stop'
$exePath = (Resolve-Path $Exe).Path
$root = Join-Path ([System.IO.Path]::GetTempPath()) ('qsodesk-start-' + [guid]::NewGuid().ToString('N'))
$suffix = if ($Arch -eq 'x86') { '-x86' } else { '' }
$base = Join-Path $root 'AFU-Tools\WavelogOfflineLogger'
$runtime = Join-Path $base "runtime\python312$suffix"
$log = Join-Path $base 'startup.log'
New-Item -ItemType Directory -Path $runtime, (Join-Path $root 'home'), (Join-Path $root 'roaming') -Force | Out-Null
# A prepared private runtime skips the download question of the first start.
Copy-Item -Path (Join-Path $PythonDirectory '*') -Destination $runtime -Recurse
if (-not (Test-Path (Join-Path $runtime 'pythonw.exe'))) { throw "pythonw.exe fehlt in $PythonDirectory" }

$saved = @{}
foreach ($name in 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'PYTHONHOME', 'PYTHONPATH') {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name)
}
$launcher = $null
try {
    $env:LOCALAPPDATA = $root
    $env:APPDATA = Join-Path $root 'roaming'
    $env:USERPROFILE = Join-Path $root 'home'
    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $launcher = Start-Process -FilePath $exePath -PassThru

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $problem = 'Zeit abgelaufen, bevor das Programmfenster offen war'
    $stableSince = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
        $text = if (Test-Path $log) { [string](Get-Content $log -Raw -Encoding UTF8) } else { '' }
        if ($text -match 'FATAL') { $problem = 'Startfehler im Protokoll'; break }
        if ($launcher.HasExited) { $problem = "Programm beendet, Code $($launcher.ExitCode)"; break }
        $app = Get-Process pythonw -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -and $_.Path.StartsWith($runtime, [StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1
        if ($text -match 'DA6IT QSODesk \S+ gestartet' -and $app -and $app.MainWindowHandle -ne 0) {
            if (-not $stableSince) { $stableSince = Get-Date; Write-Host "Fenster offen: $($app.MainWindowTitle)" }
            # Stay open for a while: the start-up tasks run after the window appears.
            if (((Get-Date) - $stableSince).TotalSeconds -ge 15) { $problem = $null; break }
        } else {
            $stableSince = $null
        }
    }
    if (Test-Path $log) { Get-Content $log -Encoding UTF8 | ForEach-Object { Write-Host "  $_" } }
    if ($problem) {
        $appDir = Get-ChildItem $base -Directory -Filter 'app-v*' | Select-Object -First 1
        if ($appDir) {
            Push-Location $appDir.FullName
            try {
                $ErrorActionPreference = 'Continue'
                & (Join-Path $runtime 'python.exe') -B -c 'import app' 2>&1 | ForEach-Object { Write-Host "  $_" }
            } finally { Pop-Location; $ErrorActionPreference = 'Stop' }
        }
        throw "Starttest fehlgeschlagen: $problem"
    }
    Write-Host "Starttest bestanden: $([System.IO.Path]::GetFileName($exePath))"
} finally {
    if ($launcher -and -not $launcher.HasExited) { & taskkill /PID $launcher.Id /T /F | Out-Null }
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    Start-Sleep -Seconds 2
    Remove-Item $root -Recurse -Force -ErrorAction SilentlyContinue
}
exit 0
