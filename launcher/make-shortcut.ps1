# Puts a "clipmind" shortcut with the clipmind icon on the Desktop and in the Start menu.
# start.bat runs this every time, so the shortcuts follow the folder if it is moved.
param([Parameter(Mandatory = $true)][string]$Root)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path $Root).Path   # start.bat passes 'folder\.' to avoid a trailing-backslash quoting bug
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
foreach ($dir in $places) {
    if (-not $dir) { continue }
    $lnk = $shell.CreateShortcut((Join-Path $dir 'clipmind.lnk'))
    $lnk.TargetPath = Join-Path $Root 'start.bat'
    $lnk.WorkingDirectory = $Root
    $lnk.IconLocation = (Join-Path $Root 'launcher\clipmind.ico') + ',0'
    $lnk.Description = 'Clip, score and shortlist moments from YouTube streams'
    $lnk.WindowStyle = 7   # the console starts minimised; the app window is what you see
    $lnk.Save()
}
