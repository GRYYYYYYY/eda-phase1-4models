#!/bin/bash
# Only unpack evidence from a stopped, trusted guest into a new directory.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
work=$(cat tools/work)
exec 9>"$work/lock"
flock -n 9 || { echo 'Guest is running' >&2; exit 2; }
mkdir -p results
d=$(mktemp -d "results/$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")
cp "$1" "$d/console.log"
if ! grep -q 'Power down' "$d/console.log";then echo "Incomplete boot. Check $d before export" >&2;exit 1;fi
e2fsck -fn "$work/out.ext4" >"$d/fsck.log" 2>&1
mkdir "$d/raw"
debugfs -R "rdump / $d/raw" "$work/out.ext4" >"$d/export.log" 2>&1
test -f "$d/raw/engine.log" && test "$(wc -l < "$d/export.log")" -le 1
( cd "$d"; find raw -type f -print0 | sort -z | xargs -0 sha256sum >RAW_SHA256SUMS; sha256sum console.log >>RAW_SHA256SUMS )
echo "$d"
