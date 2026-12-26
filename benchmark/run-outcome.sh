#!/usr/bin/env sh
# Crosshand outcome track through Sidecar, on macOS or Linux. The Windows version is run-outcome.ps1.
#   sh benchmark/run-outcome.sh [MODEL_A] [MODEL_B]      defaults: claude-code/sonnet codex/default
# Env: OUT (results-outcome), SIDECAR_URL (http://127.0.0.1:8788), DEV_ONLY=1 to skip the holdout pack.
# Sidecar's answer cache stays off. Finished calls are kept, so after a usage limit run it again to carry on.
set -eu
cd "$(dirname "$0")/.."
A="${1:-claude-code/sonnet}"; B="${2:-codex/default}"; OUT="${OUT:-results-outcome}"
export SIDECAR_URL="${SIDECAR_URL:-http://127.0.0.1:8788}"
PY="$(command -v python3 || command -v python)" || { echo "Python 3.10 or later is needed"; exit 1; }
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or later is needed"; exit 1; }
"$PY" -m pip install --quiet -e . -e benchmark
command -v sidecar >/dev/null || { echo "sidecar is not on PATH: install it from https://github.com/AK11105/sidecar and run sidecar setup"; exit 1; }
SIDECAR_TOKEN="$(sidecar token | tr -d '[:space:]')"; export SIDECAR_TOKEN
"$PY" - "$A" "$B" <<'PYEOF' || exit 1
import json, os, sys, urllib.request
base, tok = os.environ["SIDECAR_URL"], os.environ["SIDECAR_TOKEN"]
def get(path):
    r = urllib.request.Request(base + path, headers={"x-api-key": tok})
    return json.loads(urllib.request.urlopen(r, timeout=30).read())
try:
    ids = [m["id"] for m in get("/v1/models")["data"]]
except Exception as e:
    sys.exit(f"Sidecar isn't answering at {base} ({e}); start it with sidecar serve")
for m in sys.argv[1:]:
    route = m.split("/")[0]
    if not any(i == m or i.startswith(route + "/") for i in ids):
        sys.exit(f"Sidecar has no provider for {m}; connected: {', '.join(ids)}")
PYEOF
case "$A $B" in *claude-code/*) [ -f "$HOME/.claude/CLAUDE.md" ] && echo "Note: ~/.claude/CLAUDE.md exists; Claude Code may add it to every request. Rename it for a clean run." ;; esac
echo "Model A: $A   Model B: $B   Results: $OUT"
crosshand outcome
PACKS="dev"; [ "${DEV_ONLY:-0}" = 1 ] || PACKS="dev holdout"
for p in $PACKS; do
  pack="benchmark/crosshand/packs/outcome-$p-v1.yaml"
  crosshand outcome --pack "$pack" --out "$OUT/$p-static" >/dev/null
  echo "== $p pack: scored run (16 scenarios, 7 calls each)"
  crosshand outcome --pack "$pack" --out "$OUT/$p" --model-a "sidecar:$A" --model-b "sidecar:$B"
done
"$PY" -c "import os, sys, zipfile
z = zipfile.ZipFile('crosshand-outcome-results.zip', 'w', zipfile.ZIP_DEFLATED)
for d, _, fs in os.walk(sys.argv[1]):
    if os.sep + 'calls' in d + os.sep: continue
    [z.write(os.path.join(d, f)) for f in fs]" "$OUT"
echo "Done. Send back crosshand-outcome-results.zip (reports and replies to the made-up tasks only)."
