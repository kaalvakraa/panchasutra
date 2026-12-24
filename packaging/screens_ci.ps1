# Runs the screens check in one step, so the engine stays up for all of it
# (GitHub's Windows runner stops what a step started when that step ends).
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$env:PANCHASUTRA_DATA = Join-Path $env:RUNNER_TEMP 'ps-screens'
$out = Join-Path $env:RUNNER_TEMP 'engine.out'
$err = Join-Path $env:RUNNER_TEMP 'engine.err'
$eng = Start-Process python -ArgumentList 'engine.py','--port','8810' -WorkingDirectory $root -PassThru `
  -RedirectStandardOutput $out -RedirectStandardError $err
try {
  $ok = $false
  for ($i = 0; $i -lt 60 -and -not $ok; $i++) {
    Start-Sleep 2
    if ($eng.HasExited) { Get-Content $err; throw "engine stopped with code $($eng.ExitCode)" }
    try { Invoke-RestMethod http://127.0.0.1:8810/api/ps/status -TimeoutSec 3 | Out-Null; $ok = $true } catch {}
  }
  if (-not $ok) { Get-Content $err; throw 'engine did not start' }
  'Engine is up.'

  '--- Open every Market Lab page in Edge'
  python (Join-Path $root 'packaging\check_pages.py') http://127.0.0.1:8810 (Join-Path $root 'shots')
  if ($LASTEXITCODE -ne 0) { throw 'a Market Lab page failed' }

  '--- Click through every section of the app'
  $env:PANCHASUTRA_ENGINE = 'http://127.0.0.1:8810'
  Push-Location (Join-Path $root 'flutter_app')
  flutter pub get
  $said = @()
  flutter test integration_test -d windows | Tee-Object -Variable said
  $code = $LASTEXITCODE
  Pop-Location
  if ($code -ne 0) {
    # the reason as an annotation, so it can be read on the run's page without the full log
    $why = ($said | ForEach-Object { "$_".Trim() } |
      Where-Object { $_ -match '^(Expected:|Actual:|Which:|opened:|The following|A RenderFlex|Bad state|the |every |opening )|would not hit|did not|is not|was not|(screens|lists)_test\.dart:\d+' } |
      Select-Object -Unique | Select-Object -Last 14) -join ' | '
    "::error title=App click-through::$why"
    throw 'the app click-through failed'
  }

  '--- Start-up progress reached 100%'
  $j = $null
  for ($i = 0; $i -lt 90; $i++) {
    $j = Get-Content (Join-Path $env:PANCHASUTRA_DATA 'engine.json') -ErrorAction SilentlyContinue | ConvertFrom-Json
    if ($j -and $j.percent -eq 100) { break }
    Start-Sleep 2
  }
  if ($j) { "Engine: $($j.stage) $($j.percent)%"; if ($j.percent -ne 100) { throw "start-up stopped at $($j.percent)%" } }
  $s = Invoke-RestMethod http://127.0.0.1:8810/api/ps/status -TimeoutSec 5
  $s.jobs | ConvertTo-Json -Depth 3
} finally {
  if (-not $eng.HasExited) { Stop-Process -Id $eng.Id -Force }
  if (Test-Path $err) { '--- engine log (last 40 lines)'; Get-Content $err -Tail 40 }
}
