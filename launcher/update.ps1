# Updates the Windows clipmind in place to the version the app asked for (data\.update-to: version, package URL,
# SHA-256), then starts it again. start.bat runs this and exits, so its own file can be replaced.
#   1. download the new package and check its checksum
#   2. download its Docker image first: a slow or failed download changes nothing
#   3. keep the current files (data\.update\previous), copy the new ones over (never the data folder)
#   4. start clipmind; if the new version doesn't answer within 5 minutes, put the old files back and start that
# What happened goes to data\.update\result.json (the app shows it) and data\.update\update.log.
# -NoDocker -NoStart: for tests (no Docker, no starting).
param([Parameter(Mandatory = $true)][string]$Root, [switch]$NoDocker, [switch]$NoStart)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path $Root).Path
$data = Join-Path $Root 'data'
$work = Join-Path $data '.update'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$request = Join-Path $data '.update-to'
Start-Transcript -Append -Path (Join-Path $work 'update.log') | Out-Null

function Result([bool]$ok, [string]$detail) {
    $o = [ordered]@{ ok = $ok; version = $script:version; detail = $detail; at = [int][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
    Set-Content -Path (Join-Path $work 'result.json') -Value ($o | ConvertTo-Json -Compress) -Encoding ascii
}
function StartApp { if (-not $NoStart) { Start-Process -FilePath (Join-Path $Root 'start.bat') -WorkingDirectory $Root } }
function Compose([string]$dir, [string[]]$cmd) {
    if ($NoDocker) { return }
    Push-Location $dir
    try { & docker compose @cmd; if ($LASTEXITCODE -ne 0) { throw "docker compose $($cmd -join ' ') failed" } } finally { Pop-Location }
}

$lines = @(Get-Content -Path $request)
$script:version, $url, $sum = $lines[0], $lines[1], ($lines + @(''))[2]
Remove-Item -Path $request
Start-Sleep -Seconds 2   # let start.bat finish exiting before its file is replaced

$prev = Join-Path $work 'previous'
try {
    $zip = Join-Path $work 'new.zip'
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    if ($sum -and (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower() -ne $sum.Trim().ToLower()) {
        throw 'the download is damaged (checksum mismatch)'
    }
    $x = Join-Path $work 'new'
    if (Test-Path $x) { Remove-Item -Recurse -Force $x }
    Expand-Archive -Path $zip -DestinationPath $x
    $new = Get-ChildItem -Path $x -Directory | Select-Object -First 1
    if (-not $new -or -not (Test-Path (Join-Path $new.FullName 'start.bat'))) { throw 'the package has no start.bat' }
    Compose $new.FullName @('pull')                       # the new image, while the old version stays intact
    Compose $Root @('down')
    if (Test-Path $prev) { Remove-Item -Recurse -Force $prev }
    New-Item -ItemType Directory -Path $prev | Out-Null
    Get-ChildItem -Path $Root -Force | Where-Object Name -ne 'data' | Copy-Item -Destination $prev -Recurse -Force
    Get-ChildItem -Path $new.FullName -Force | Where-Object Name -ne 'data' | Copy-Item -Destination $Root -Recurse -Force
} catch {
    Write-Host "update failed before anything changed: $_"
    Result $false "$_"
    StartApp
    exit 1
}

StartApp
if ($NoStart) { Result $true ''; exit 0 }
$ok = $false
for ($i = 0; $i -lt 60 -and -not $ok; $i++) {
    Start-Sleep -Seconds 5
    $port = '8765'
    if (Test-Path (Join-Path $data '.port')) { $port = (Get-Content -Raw (Join-Path $data '.port')).Trim() }
    try { $ok = ((Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/update" -TimeoutSec 5).current -eq $script:version) } catch { }
}
if ($ok) { Result $true ''; exit 0 }

Write-Host 'the new version did not answer: putting the old one back'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'launcher\window.ps1') -Action close -Root $Root
Start-Sleep -Seconds 15  # the new start.bat sees its window close and stops clipmind
try { Compose $Root @('down') } catch { }
Get-ChildItem -Path $prev -Force | Copy-Item -Destination $Root -Recurse -Force
Result $false 'the new version did not start; see data\.update\update.log'
StartApp
exit 1
