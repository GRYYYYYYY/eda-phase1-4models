#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p tools evidence
exec 8>tools/run.lock
flock -n 8
for step in packages builddeps xfs-tools kernel-src kernel engine;do
 log=$(mktemp "evidence/build-$step.XXXXXXXX")
 echo "$step -> $log"
 bash "$step.sh" >"$log" 2>&1 || { tail -20 "$log"; exit 1; }
done
python3 -B fetch-version.py docker-compose-plugin@2.32.4
