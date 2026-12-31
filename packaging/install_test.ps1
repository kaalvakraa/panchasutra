# Clean install, first start, update and uninstall of the Panchasutra setup, as a user would do it (silently).
# Used by .github/workflows/windows-installer.yml on Windows Server 2022 and 2025:
#   ./packaging/install_test.ps1 -Old Panchasutra-Setup-0.0.1.exe -New Panchasutra-Setup-0.1.0.N.exe
param([Parameter(Mandatory)] [string]$Old, [Parameter(Mandatory)] [string]$New)
$ErrorActionPreference = 'Stop'
$app = Join-Path $env:LOCALAPPDATA 'Programs\Panchasutra'
$data = Join-Path $env:LOCALAPPDATA 'Panchasutra\data'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{6F0C3B2E-6A4D-4C59-9B1E-5A8C2D7F3E41}_is1'
$silent = '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-'
Remove-Item Env:PANCHASUTRA_DATA -ErrorAction SilentlyContinue

$script:step = 'start'
function Step($t) { $script:step = $t; Write-Host "== $t" }
# what went wrong, where the run's page shows it without the log
trap {
  $log = (Get-Content "$data\engine.log" -ErrorAction SilentlyContinue | Select-Object -Last 6) -join ' | '
  Write-Host "::error title=Install test: $($script:step)::$($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber)). Engine log: $log"
  exit 1
}
function Install($exe) {
  $p = Start-Process -FilePath (Resolve-Path $exe) -ArgumentList $silent -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "setup $exe exited with $($p.ExitCode)" }
}
function Version { (Get-ItemProperty $key -ErrorAction Stop).DisplayVersion }
function EngineUp {
  try { Invoke-RestMethod http://127.0.0.1:8810/api/ps/status -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}
function StartApp {
  $p = Start-Process -FilePath "$app\Panchasutra.exe" -PassThru
  for ($i = 0; $i -lt 90 -and -not (EngineUp); $i++) { Start-Sleep 2 }
  if (-not (EngineUp)) { Get-Content "$data\engine.log" -ErrorAction SilentlyContinue | Select-Object -Last 40; throw 'the installed app did not start its engine' }
  $j = Get-Content "$data\engine.json" | ConvertFrom-Json
  for ($i = 0; $i -lt 30 -and $j.percent -ne 100; $i++) { Start-Sleep 2; $j = Get-Content "$data\engine.json" | ConvertFrom-Json }
  if ($j.percent -ne 100) { throw "start-up stopped at $($j.percent)% ($($j.stage))" }
  $page = (Invoke-WebRequest http://127.0.0.1:8810/ -UseBasicParsing -TimeoutSec 10).Content
  if ($page -notmatch '<title>Market Lab') { throw 'Market Lab is missing' }
  return $p
}
function StopApp($p) {
  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  for ($i = 0; $i -lt 15 -and (EngineUp); $i++) { Start-Sleep 1 }
  if (EngineUp) { throw 'the engine kept running after the app closed' }
}

Step 'Clean install of the older version'
if (Test-Path $app) { throw "$app already exists on a clean machine" }
Install $Old
foreach ($f in 'Panchasutra.exe', 'engine\panchasutra-engine.exe', 'unins000.exe', 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') { if (-not (Test-Path "$app\$f")) { throw "missing after install: $f" } }
if ((Version) -ne '0.0.1') { throw "installed version is $(Version), expected 0.0.1" }
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Panchasutra\Panchasutra.lnk")) { throw 'no Start menu shortcut' }
"installed $(Version) in $app"

Step 'First start'
$p = StartApp
$apiKey = (Get-Content "$data\engine.json" | ConvertFrom-Json).token
$r = Invoke-RestMethod http://127.0.0.1:8810/api/ps/settings -Method Post -ContentType 'application/json' -Headers @{ 'X-Requested-With' = 'marketlab'; 'X-Panchasutra-Token' = $apiKey } -Body '{"eod_time": "16:20"}'
if ($r.settings.eod_time -ne '16:20') { throw 'could not save a setting' }
StopApp $p
"first start reached Ready 100%, a setting was saved, and the engine stopped with the app"

Step 'Update to the new version while the app is running'
$p = StartApp
Install $New
if (-not $p.HasExited) { throw 'the update did not close the running app' }
if (EngineUp) { throw 'the old engine kept running through the update' }
$v = Version
if ($v -eq '0.0.1') { throw 'the version did not change after the update' }
$s = Get-Content "$data\ps\settings.json" | ConvertFrom-Json
if ($s.eod_time -ne '16:20') { throw 'the update lost your settings' }
$p = StartApp
"updated to $v; settings kept; the updated app starts"

foreach ($n in 1..3) {                                      # three times: a fault while closing does not come every time
Step "Close the window, as a user does ($n of 3)"
$null = $p.Handle                                          # keeps the exit code readable
$apiKey = (Get-Content "$data\engine.json" | ConvertFrom-Json).token
Invoke-RestMethod http://127.0.0.1:8810/api/ps/settings -Method Post -ContentType 'application/json' -Headers @{ 'X-Requested-With' = 'marketlab'; 'X-Panchasutra-Token' = $apiKey } -Body '{"tray_until_eod": false}' | Out-Null
Start-Sleep 12                                             # the app reads its settings, and its window is up
$t = Get-Date
if (-not $p.CloseMainWindow()) { throw 'the app has no window to close' }
if (-not $p.WaitForExit(15000)) { $p.Refresh(); throw "the app was still there 15 seconds after its window was closed (window handle $($p.MainWindowHandle), title '$($p.MainWindowTitle)', responding $($p.Responding))" }
$took = [int]((Get-Date) - $t).TotalMilliseconds
if ($p.ExitCode -ne 0) { throw "the app crashed while closing: exit code 0x$('{0:X8}' -f $p.ExitCode)" }
for ($i = 0; $i -lt 15 -and (EngineUp); $i++) { Start-Sleep 1 }
if (EngineUp) { throw 'the engine kept running after the window was closed' }
"closed in $took ms with exit code 0"
$p = StartApp
}

Step 'Uninstall while the app is running'
$p = Start-Process -FilePath "$app\unins000.exe" -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
for ($i = 0; $i -lt 30 -and (Test-Path "$app\Panchasutra.exe"); $i++) { Start-Sleep 2 }
if (Test-Path "$app\Panchasutra.exe") { throw 'the app is still there after uninstall' }
if (Test-Path "$app\engine\panchasutra-engine.exe") { throw 'the engine is still there after uninstall' }
if (Get-ItemProperty $key -ErrorAction SilentlyContinue) { throw 'the uninstall entry is still in Windows settings' }
if (Get-Process panchasutra-engine -ErrorAction SilentlyContinue) { throw 'an engine is still running after uninstall' }
if (-not (Test-Path "$data\ps\settings.json")) { throw 'uninstall removed your data (it should keep it)' }
"uninstalled cleanly; your data in $data was kept"
Write-Host "Install test passed on $((Get-CimInstance Win32_OperatingSystem).Caption)"
