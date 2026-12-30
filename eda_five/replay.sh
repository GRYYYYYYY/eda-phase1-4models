#!/usr/bin/env bash
# Run only self-authored calibration fixtures, with no external services.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
: "${CAD:?Set CAD to the absolute path of the extracted OSS CAD Suite}"
export PATH="$CAD/bin:$PATH"
out=$(mktemp -d)
printf 'Output directory %s\n' "$out"
python3 -IB rtl/generate.py "$out/data"
python3 -IB rtl/evaluate.py "$out/data" --audit "$out/iv"
python3 -B rtl/format.py "$out/data" "$out/staged"
python3 -B rtl/test.py "$out/data" "$out/staged" "$out/baselines"
python3 -B rtl/ledgers.py "$out/data" "$out/baselines"
python3 -IB rtl/evaluate.py "$out/data" --predictions "$out/baselines/development-copy.jsonl" >"$out/score.json"
python3 -IB curve.py "$out/data" >"$out/curve.json"
status=0
python3 -B rtl/admission.py "$out/data" "$out/staged" || status=$?
test "$status" = 2
echo 'Public calibration checks passed. No training or data export.'
