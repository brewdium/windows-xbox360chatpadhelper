# Start the chatpad tray driver automatically when you log in (no admin needed).
#   powershell -ExecutionPolicy Bypass -File tools\startup.ps1 install
#   powershell -ExecutionPolicy Bypass -File tools\startup.ps1 uninstall
param([ValidateSet('install', 'uninstall')][string]$Action = 'install')

$root = Split-Path -Parent $PSScriptRoot
$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Xbox 360 Chatpad.lnk'
$pythonw = 'C:\Program Files\Python312\pythonw.exe'

if ($Action -eq 'install') {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
    $s.TargetPath = $pythonw
    $s.Arguments = '-m chatpad360.tray'
    $s.WorkingDirectory = $root
    $s.Description = 'Xbox 360 Chatpad driver'
    $s.Save()
    Write-Output "Created $lnk"
} else {
    Remove-Item $lnk -ErrorAction SilentlyContinue
    Write-Output "Removed $lnk"
}
