$procs = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like '*zaryadka*app.py*' })
if ($procs.Count -gt 0) {
    $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Write-Host ("Zaryadka stopped (" + $procs.Count + ")")
} else {
    Write-Host "Zaryadka is not running"
}
