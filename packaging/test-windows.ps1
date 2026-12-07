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
Write-Host 'Windows launcher OK'
exit 0   # start.bat's own exit code (Docker can't start the Linux image here) is not the test's
