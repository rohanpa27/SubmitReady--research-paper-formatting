#!/usr/bin/env bash
# End-to-end check of a running server:  scripts/smoke.sh http://localhost:8000
set -euo pipefail
base=$1; dir=$(mktemp -d); jar="$dir/cookies"
for _ in $(seq 30); do curl -fs "$base/healthz" >/dev/null 2>&1 && break; sleep 1; done
curl -fs "$base/healthz" >/dev/null
python3 - "$dir/paper.tex" <<'PY'
import sys
open(sys.argv[1], "w").write("\\documentclass{article}\\title{Smoke test}\\begin{document}\\section{Introduction}Hello.\\end{document}\n")
PY
token=$(curl -fs -c "$jar" -b "$jar" "$base/" | grep -o 'name="csrf" value="[^"]*"' | head -1 | cut -d'"' -f4)
report=$(curl -fsL -c "$jar" -b "$jar" -F "csrf=$token" -F journal=plos-one -F "manuscript=@$dir/paper.tex" "$base/check")
grep -q "Readiness report" <<<"$report"
echo "smoke test passed"
