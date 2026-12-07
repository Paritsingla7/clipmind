# Picks the port clipmind runs on and writes it to data\.port (start.bat and stop.bat read it).
#   8765, or the port remembered last time; if another app has it, the next free one (8765-8799).
#   -Forced N: a port the user chose (CLIPMIND_HOST_PORT); never swapped for another.
# Exit code: 0 = use the port in data\.port, 3 = same but it moved (start.bat says so),
#            2 = the forced port is used by another app, 1 = no free port.
param([Parameter(Mandatory = $true)][string]$Root, [string]$Forced = '')
$file = Join-Path (Resolve-Path $Root).Path 'data\.port'

function Test-Clipmind([int]$p) {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$p/api/settings" -UseBasicParsing -TimeoutSec 3
        return $r.Content -match '"threshold"'
    } catch { return $false }
}
function Test-Taken([int]$p) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue)
}
function Use([int]$p, [int]$code) {
    New-Item -ItemType Directory -Force -Path (Split-Path $file) | Out-Null
    Set-Content -Path $file -Value $p -Encoding ascii -NoNewline
    exit $code
}

$start = 8765
if ($Forced) { $start = [int]$Forced }
elseif (Test-Path $file) { $start = [int](Get-Content $file -Raw).Trim() }

if ((Test-Clipmind $start) -or -not (Test-Taken $start)) { Use $start 0 }
if ($Forced) { exit 2 }
foreach ($p in 8765..8799) {
    if (Test-Clipmind $p) { Use $p 0 }
    if (-not (Test-Taken $p)) { Use $p 3 }
}
exit 1
