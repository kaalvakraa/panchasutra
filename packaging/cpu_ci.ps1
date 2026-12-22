# Processor use on GitHub's Windows runner (docs/perf, targets T1-T14), in one step so everything it starts stays up.
#  1. The engine harness (python -m ps.perfbench): engine.py with a simulated Angel One stream for 520 stocks,
#     uncontended (T1, T2, T4, T9, T12 engine side), then next to a program that keeps every logical processor busy
#     (T10, T11, T13), and the candles of the two runs compared (T13).
#  2. The installed app: Panchasutra.exe, its engine and its WebView2 processes, on the first screen and minimised
#     (T1 and T4 for the window and WebView2 parts), sampled by packaging/cpu_sampler.py.
# Results: $env:RUNNER_TEMP\cpu\*.json and summary*.md. A hosted runner is not a client's laptop: say so with the numbers.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $env:RUNNER_TEMP 'cpu'
New-Item -ItemType Directory -Force $out | Out-Null
Set-Location $root

'--- 1. Engine harness, uncontended'
python -m ps.perfbench --scenarios steady,scan,free,hidden,lab --secs 120 --out $out
if ($LASTEXITCODE -ne 0) { throw 'the engine harness failed' }
'--- 1. Engine harness, every logical processor busy'
python -m ps.perfbench --scenarios steady,scan --secs 120 --compete --probe --label busy --out $out
if ($LASTEXITCODE -ne 0) { throw 'the busy run failed' }
'--- Candles alone vs. busy (must be identical)'
python -m ps.perfbench --compare (Join-Path $out 'steady.json') (Join-Path $out 'steady-busy.json') | Tee-Object (Join-Path $out 'compare.json')

'--- 2. The installed app'
$setup = Get-ChildItem (Join-Path $root 'dist') -Filter 'Panchasutra-Setup-*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $setup) { 'No setup .exe in dist: skipping the app part.'; exit 0 }
Start-Process $setup.FullName -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-' -Wait
$app = Join-Path $env:LOCALAPPDATA 'Programs\Panchasutra'
$data = Join-Path $env:LOCALAPPDATA 'Panchasutra\data'
New-Item -ItemType Directory -Force $data | Out-Null
Copy-Item (Join-Path $out 'seed-520\*') $data -Recurse -Force
$ws = 18765
$start = [math]::Floor([double](Get-Date -UFormat %s)) + 3
$target = [DateTimeOffset]::new(2026, 12, 22, 12, 0, 0, [TimeSpan]::FromHours(5.5)).ToUnixTimeSeconds()
$offset = $target - ($start + 60)
$sim = Start-Process python -ArgumentList 'tools\sim_ws_server.py', '--port', $ws, '--stocks', 520, '--offset', $offset, '--start', $start -PassThru -WindowStyle Hidden
$env:PANCHASUTRA_TEST = '1'; $env:PANCHASUTRA_OFFLINE = '1'
$env:PANCHASUTRA_CLOCK_OFFSET = "$offset"; $env:PANCHASUTRA_SIM_WS = "ws://127.0.0.1:$ws/"
$p = Start-Process (Join-Path $app 'Panchasutra.exe') -PassThru
try {
  Start-Sleep 60
  python packaging\cpu_sampler.py --secs 120 --label 'first screen' --json (Join-Path $out 'app-visible.json')
  Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr h, int c);'
  $p.Refresh()
  [W.U]::ShowWindow($p.MainWindowHandle, 6) | Out-Null      # SW_MINIMIZE
  Start-Sleep 10
  python packaging\cpu_sampler.py --secs 120 --label 'minimised' --json (Join-Path $out 'app-minimised.json')
  [W.U]::ShowWindow($p.MainWindowHandle, 9) | Out-Null      # SW_RESTORE
} finally {
  Get-Process Panchasutra, panchasutra-engine -ErrorAction SilentlyContinue | Stop-Process -Force
  if (-not $sim.HasExited) { Stop-Process -Id $sim.Id -Force }
}
Get-Content (Join-Path $out 'summary.md'), (Join-Path $out 'summary-busy.md')
Get-Content (Join-Path $out 'app-visible.json'), (Join-Path $out 'app-minimised.json')
