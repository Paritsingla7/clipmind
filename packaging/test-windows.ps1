# Tests the Windows launcher's port handling on a real Windows machine (CI: windows-latest).
# Needs the unzipped Windows package as -Pkg. Docker can't run clipmind there (Linux image), so this checks
# everything up to starting the container: picking the port, remembering it, refusing a forced busy port.
param([Parameter(Mandatory = $true)][string]$Pkg)
$ErrorActionPreference = 'Stop'
$Pkg = (Resolve-Path $Pkg).Path
$portFile = Join-Path $Pkg 'data\.port'
function Check($ok, $what) { if (-not $ok) { Write-Host "FAIL: $what"; exit 1 } else { Write-Host "ok: $what" } }
function Pick([string]$forced = '') {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Pkg 'launcher\port.ps1') -Root $Pkg -Forced $forced
    return $LASTEXITCODE
}

Remove-Item $portFile -ErrorAction SilentlyContinue
Check ((Pick) -eq 0 -and (Get-Content $portFile) -eq '8765') 'free port: 8765'

# another app on 8765
$other = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 8765)
$other.Start()
Remove-Item $portFile
Check ((Pick) -eq 3 -and (Get-Content $portFile) -eq '8766') 'busy 8765: moves to 8766 and says so'
Check ((Pick) -eq 0 -and (Get-Content $portFile) -eq '8766') 'next start: remembers 8766'
Check ((Pick '8765') -eq 2) 'forced busy port: refused'

# start.bat itself (input from NUL so its pause does not wait)
$env:CLIPMIND_HOST_PORT = '8765'
$out = cmd /c "`"$Pkg\start.bat`" < NUL" 2>&1 | Out-String
Check ($LASTEXITCODE -eq 1 -and $out -match 'used by another app') "start.bat refuses a forced busy port`n$out"
Remove-Item Env:CLIPMIND_HOST_PORT
Remove-Item $portFile
$out = cmd /c "`"$Pkg\start.bat`" < NUL" 2>&1 | Out-String
Check ($out -match 'clipmind uses port 8766') "start.bat moves to 8766`n$out"
$other.Stop()

# ---- the updater (launcher\update.ps1), without Docker: swaps the files, keeps data, refuses a damaged download
$data = Join-Path $Pkg 'data'
Set-Content -Path (Join-Path $data 'keep.txt') -Value 'my clips'
$rel = Join-Path $env:RUNNER_TEMP 'release'
$newDir = Join-Path $rel 'clipmind-9.9.9-windows'
New-Item -ItemType Directory -Force -Path $newDir | Out-Null
Get-ChildItem -Path $Pkg -Force | Where-Object Name -ne 'data' | Copy-Item -Destination $newDir -Recurse -Force
Add-Content -Path (Join-Path $newDir 'start.bat') -Value 'rem new-version-marker'
$zip = Join-Path $rel 'new.zip'
Compress-Archive -Path $newDir -DestinationPath $zip -Force
$sum = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
$server = Start-Process -FilePath python -ArgumentList '-m', 'http.server', '8790', '--bind', '127.0.0.1' -WorkingDirectory $rel -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 3
function Update-Clipmind([string]$hash) {
    Set-Content -Path (Join-Path $data '.update-to') -Value "9.9.9`nhttp://127.0.0.1:8790/new.zip`n$hash" -Encoding ascii
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Pkg 'launcher\update.ps1') -Root $Pkg -NoDocker -NoStart | Out-Null
    return (Get-Content -Raw (Join-Path $data '.update\result.json') | ConvertFrom-Json)
}
$before = (Get-FileHash (Join-Path $Pkg 'start.bat')).Hash
$r = Update-Clipmind ('0' * 64)
Check (-not $r.ok -and $r.detail -match 'damaged' -and (Get-FileHash (Join-Path $Pkg 'start.bat')).Hash -eq $before) 'damaged download: nothing changes'
$r = Update-Clipmind $sum
Check ($r.ok -and (Select-String -Path (Join-Path $Pkg 'start.bat') -Pattern 'new-version-marker' -Quiet)) 'update: new files in place'
Check ((Get-Content (Join-Path $data 'keep.txt')) -eq 'my clips' -and -not (Test-Path (Join-Path $data '.update-to'))) 'update: data kept, request done'
Check (-not (Select-String -Path (Join-Path $data '.update\previous\start.bat') -Pattern 'new-version-marker' -Quiet)) 'update: old files kept for a rollback'
Stop-Process -Id $server.Id -Force
Write-Host 'Windows launcher OK'
exit 0   # start.bat's own exit code (Docker can't start the Linux image here) is not the test's
