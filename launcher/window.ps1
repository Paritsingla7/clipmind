# The clipmind app window (Edge with its own profile in data\.window).
#   -Action isopen   exit code 0 when the window is open, 1 when not
#   -Action close    closes it
param([Parameter(Mandatory = $true)][ValidateSet('isopen', 'close')][string]$Action,
      [Parameter(Mandatory = $true)][string]$Root)
$profileDir = Join-Path (Resolve-Path $Root).Path 'data\.window'
$procs = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($profileDir) }
if ($Action -eq 'isopen') { if ($procs) { exit 0 } else { exit 1 } }
$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
