#!/bin/bash
# Prebuild original task images on a private copy, with no reference payload.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
seed=$(cat tools/work)
test ! -e "$seed/atlas/pid"
root=$(mktemp -d /tmp/p1-prebuild.XXXXXXXX)
echo "Prebuild: $root"
work=$root/guest-env
mkdir -p "$work"/{guest,tools,disk}
cp prepare.sh boot.sh export.sh "$work/"
cp guest/{boot.sh,run-check.sh,registry.py,prebuild.py} "$work/guest/"
for f in linux engine versions host;do ln -s "$PWD/tools/$f" "$work/tools/$f";done
ln -s "$PWD/results" "$work/results"
echo "$work/disk" >"$work/tools/work"
cp --reflink=auto --sparse=always "$seed/docker.xfs" "$seed/inputs.ext4" "$work/disk/"
bash "$work/prepare.sh" >"$work/console.log" 2>&1
MEM=12G bash "$work/boot.sh" mode=prebuild |tee -a "$work/console.log"
out=$(bash "$work/export.sh" console.log)
echo "Evidence: $out"
test "$(grep -c '^CACHED ' "$work/console.log")" = 4
grep -q 'CHECK_RC=0' "$work/console.log"
echo "Cache ready: $work/disk"
