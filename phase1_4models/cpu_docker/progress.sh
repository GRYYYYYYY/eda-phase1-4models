#!/bin/bash
# A read-only hint. The guest filesystem may not be flushed until sync/shutdown.
set -euo pipefail
cd "$(dirname "$0")"
work=$(cat tools/work)
date -u
if [[ -e "$work/atlas/pid" ]]; then
 pid=$(cat "$work/atlas/pid")
 ps -p "$pid" -o pid,etimes,stat,pcpu,comm || :
fi
du -h "$work/docker.xfs" "$work/out.ext4"
for f in pull.log engine.log; do
 debugfs -R "cat $f" "$work/out.ext4" 2>/dev/null | tr -d '\000'|tail -n 2 |cut -c1-240
done
debugfs -R "ls -l trials" "$work/out.ext4" 2>/dev/null |tail -5
