$pyw = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) {
    Write-Host "pyw.exe not found - Python launcher is missing"
    exit 1
}
$app = Join-Path $PSScriptRoot "app.py"
$startup = [Environment]::GetFolderPath('Startup')
$lnk = Join-Path $startup 'Zaryadka.lnk'
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = '-3 "' + $app + '"'
$s.WorkingDirectory = $PSScriptRoot
$s.WindowStyle = 7
$s.Save()
Write-Host ("Autostart enabled: " + $lnk)
