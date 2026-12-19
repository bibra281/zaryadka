$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Zaryadka.lnk'
if (Test-Path $lnk) {
    Remove-Item $lnk -Force
    Write-Host "Autostart disabled"
} else {
    Write-Host "Autostart was not enabled"
}
