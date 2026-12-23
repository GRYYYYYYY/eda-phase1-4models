#!/bin/bash
# Only allow reference-validation workloads on this private CPU Docker engine.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mode=${1:-smoke}
case "$mode" in smoke|bridge|gcd|gcd-oracle|axis-arb-mux|dds|i2c|rest|all) ;; *) echo "Invalid mode" >&2;exit 2;; esac
test "$#" -le 1
mkdir -p evidence tools results
exec 8>tools/run.lock
flock -n 8 || { echo 'Another CPU Docker run is active' >&2; exit 2; }
[ "$(uname -m)" = x86_64 ] && [ -x tools/linux ] || { echo 'Run bash build.sh first' >&2; exit 2; }
if [[ -f tools/work && -d $(cat tools/work) ]];then
  work=$(cat tools/work)
  flock -n "$work/lock" true || { echo 'Guest busy' >&2;exit 2; }
fi
( cd ..; source env.sh; python -c 'import core;core.verify()' )
log=$(mktemp "evidence/$mode-$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")
echo "Console: $log"
if [[ -f tools/work && -e $(cat tools/work)/out.ext4 ]];then
  work=$(cat tools/work)
  mv -n "$work/out.ext4" "$work/out.$(basename "$log").previous"
fi
bash prepare.sh >>"$log" 2>&1
work=$(cat tools/work)
if [ ! -f "$work/inputs.ext4" ] || [ "${REFRESH_INPUTS:-0}" = 1 ];then bash inputs.sh >>"$log" 2>&1;fi
case "$mode" in smoke|bridge) ;; *) bash ensure_cache.sh;; esac
bash boot.sh "mode=$mode" 2>&1 | tee -a "$log"
out=$(bash export.sh "$log")
echo "Evidence: $out"
test -n "$out"
if [ "$mode" = bridge ];then
  grep -q 'SYNTHETIC_BRIDGE_PASS' "$log"
  test -s "$out/raw/bridge.json"
  mode=smoke
fi
( here=$PWD; cd ..; source env.sh; cd "$here"; python verify.py --require "$mode" --csv "$out/checks.csv" "$out" )
grep -q 'CHECK_RC=0' "$log"
