# Starts PostgreSQL/PostGIS, the API (port 8011) and the frontend (port 5173) on this machine.
# Heavy files live in C:\sgai (outside OneDrive). Run from the project root:  .\scripts\start_dev.ps1
$ErrorActionPreference = "Stop"
$sgai = "C:\sgai"
$root = Split-Path -Parent $PSScriptRoot

# PostgreSQL gets its own PATH only inside this call: its DLLs must not shadow conda's.
& "$sgai\pg\pgsql\bin\pg_ctl.exe" -D "$sgai\pgdata" status *> $null
if ($LASTEXITCODE -ne 0) {
    Start-Process -WindowStyle Hidden "$sgai\pg\pgsql\bin\pg_ctl.exe" -ArgumentList "-D `"$sgai\pgdata`" -l `"$sgai\pg.log`" start"
    Start-Sleep -Seconds 4
}

$env:GDAL_DATA = "$sgai\env\Library\share\gdal"
$env:PYTHONPATH = $root
Start-Process -WindowStyle Hidden -WorkingDirectory $root -RedirectStandardOutput "$sgai\backend.log" -RedirectStandardError "$sgai\backend.err.log" `
    "$sgai\env\python.exe" -ArgumentList "-m uvicorn backend.app.main:app --host 127.0.0.1 --port 8011"
Start-Process -WindowStyle Hidden -WorkingDirectory "$root\frontend" -RedirectStandardOutput "$sgai\frontend.log" -RedirectStandardError "$sgai\frontend.err.log" `
    node -ArgumentList "node_modules\vite\bin\vite.js --host 127.0.0.1 --port 5173"
Write-Host "API http://127.0.0.1:8011/docs   App http://127.0.0.1:5173"
