<#
Crosshand outcome track through Sidecar, on your own computer (Windows PowerShell 5.1 or PowerShell 7).

  .\benchmark\run-outcome.ps1                                   # Claude plan as model A, ChatGPT plan as model B
  .\benchmark\run-outcome.ps1 -ModelA claude-code/sonnet -ModelB local/qwen3:8b

Needs Python 3.10 or later and a running Sidecar (sidecar setup, then sidecar serve or sidecar service install).
Every call goes through Sidecar with its answer cache off. Finished calls are kept in the results folder, so if a
plan's usage limit stops the run, run the same command again later and it carries on. At the end it writes
crosshand-outcome-results.zip with the reports and every reply, for you to send back.
#>
param(
  [string]$ModelA = "claude-code/sonnet",
  [string]$ModelB = "codex/default",
  [string]$Out = "results-outcome",
  [string]$SidecarUrl = "http://127.0.0.1:8788",
  [switch]$DevOnly
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Fail($msg) { Write-Host "`n$msg" -ForegroundColor Red; exit 1 }

# Python
$py = $null
foreach ($c in @("py -3", "python", "python3")) {
  try { $v = & ([scriptblock]::Create("$c -c `"import sys; print(sys.version_info >= (3, 10))`"")) 2>$null; if ($v -eq "True") { $py = $c; break } } catch {}
}
if (-not $py) { Fail "Python 3.10 or later was not found. Install it from python.org, then run this again." }
Write-Host "Python: $py"
& ([scriptblock]::Create("$py -m pip install --quiet -e . -e benchmark")) | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Installing PCST and Crosshand failed (pip install -e . -e benchmark)." }

# Sidecar
if (-not (Get-Command sidecar -ErrorAction SilentlyContinue)) { Fail "sidecar is not on PATH. Install it from https://github.com/AK11105/sidecar, then run sidecar setup." }
$env:SIDECAR_TOKEN = (& sidecar token).Trim()
$env:SIDECAR_URL = $SidecarUrl
$hdr = @{ "x-api-key" = $env:SIDECAR_TOKEN }
try { $status = Invoke-RestMethod -Uri "$SidecarUrl/sidecar/status" -Headers $hdr -TimeoutSec 20 }
catch { Fail "Sidecar isn't answering at $SidecarUrl. Start it with sidecar serve (or sidecar service install)." }
$ids = (Invoke-RestMethod -Uri "$SidecarUrl/v1/models" -Headers $hdr -TimeoutSec 30).data | ForEach-Object { $_.id }
foreach ($m in @($ModelA, $ModelB)) {
  $route = $m.Split("/")[0]
  if (-not ($ids | Where-Object { $_ -eq $m -or $_.StartsWith("$route/") })) {
    Fail "Sidecar has no provider for $m. Connected: $($ids -join ', '). Run sidecar setup, or pick with -ModelA / -ModelB."
  }
}

# Claude Code reads your own CLAUDE.md even with its system prompt replaced; it would change model A's answers.
$md = Join-Path $env:USERPROFILE ".claude\CLAUDE.md"
if ((Test-Path $md) -and ($ModelA -like "claude-code/*" -or $ModelB -like "claude-code/*")) {
  Write-Host "Note: $md exists. Claude Code may add it to every request. For a clean run, rename it until this finishes." -ForegroundColor Yellow
}

Write-Host "`nModel A: $ModelA    Model B: $ModelB    Results: $Out`n"
& ([scriptblock]::Create("$py -m crosshand.cli outcome")) ; if ($LASTEXITCODE -ne 0) { Fail "A checker failed its own validation; nothing was run." }
$packs = @("dev")
if (-not $DevOnly) { $packs += "holdout" }
foreach ($p in $packs) {
  $pack = "benchmark/crosshand/packs/outcome-$p-v1.yaml"
  Write-Host "`n== $p pack: model-free part"
  & ([scriptblock]::Create("$py -m crosshand.cli outcome --pack $pack --out $Out/$p-static")) | Out-Null
  Write-Host "== $p pack: scored run (16 scenarios, 7 calls each; long chats take a few minutes each)"
  & ([scriptblock]::Create("$py -m crosshand.cli outcome --pack $pack --out $Out/$p --model-a sidecar:$ModelA --model-b sidecar:$ModelB"))
  if ($LASTEXITCODE -ne 0) { Fail "The $p run stopped. Run the same command again to carry on." }
}

$status | ConvertTo-Json -Depth 6 | Set-Content "$Out/sidecar-status.json"
$zip = "crosshand-outcome-results.zip"
$stage = Join-Path ([IO.Path]::GetTempPath()) "crosshand-outcome-send"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
Copy-Item $Out $stage -Recurse
Get-ChildItem $stage -Recurse -Directory -Filter calls | Remove-Item -Recurse -Force
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip
Remove-Item $stage -Recurse -Force
Write-Host "`nDone. Reports: $Out\dev\REPORT.md$(if (-not $DevOnly) { " and $Out\holdout\REPORT.md" })"
Write-Host "Send back $zip (it holds the reports and every reply to the benchmark's made-up tasks, nothing else)."
