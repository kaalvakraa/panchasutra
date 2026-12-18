# Frame timings for scrolling and switching sections, on the app now and on the app as it was before the
# redesign (4570df7), one after the other on the same machine with the same made-up day.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$app = Join-Path $root 'flutter_app'

function Measure-App([string]$dir, [string]$label, [string]$out) {
  Push-Location $dir
  try {
    $env:PERF_LABEL = $label
    $env:PERF_OUT = $out
    flutter pub get
    flutter drive --profile -d windows --driver test_driver/perf_driver.dart --target perf/scroll_perf_test.dart
    if ($LASTEXITCODE -ne 0) { throw "the timing run failed for $label" }
  } finally { Pop-Location }
}

'--- The app now'
Measure-App $app 'now' (Join-Path $env:RUNNER_TEMP 'perf-now.json')

'--- The app before the redesign (4570df7), with the same timing test copied in'
$old = Join-Path $env:RUNNER_TEMP 'before'
git -C $root worktree add $old 4570df7
$oldApp = Join-Path $old 'flutter_app'
Copy-Item -Recurse -Force (Join-Path $app 'perf') $oldApp
Copy-Item -Recurse -Force (Join-Path $app 'test_driver') $oldApp
$pub = Join-Path $oldApp 'pubspec.yaml'
$text = Get-Content -Raw $pub
if ($text -notmatch 'flutter_driver:') {
  $text = $text -replace "dev_dependencies:\r?\n", "dev_dependencies:`n  flutter_driver:`n    sdk: flutter`n"
  Set-Content -NoNewline -Path $pub -Value $text
}
Measure-App $oldApp 'before (4570df7)' (Join-Path $env:RUNNER_TEMP 'perf-before.json')
