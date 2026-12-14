# Runs every test layer. Servers must be running for the browser test (start_dev.ps1).
$root = Split-Path -Parent $PSScriptRoot
$env:GDAL_DATA = "C:\sgai\env\Library\share\gdal"; $env:PYTHONPATH = $root
Push-Location $root
& C:\sgai\env\python.exe -m pytest -q -p no:cacheprovider        # add: -m "not network" to skip real-data tests
Push-Location frontend; node node_modules\typescript\bin\tsc -b --noEmit; node node_modules\vitest\vitest.mjs run; Pop-Location
$env:NODE_PATH = "C:\sgai\e2e\node_modules"
foreach ($t in "workflow", "answers", "threed") { node "frontend\e2e\$t.e2e.cjs" "C:\sgai\e2e\shot_$t.png" }
Pop-Location
