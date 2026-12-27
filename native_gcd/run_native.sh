#!/bin/bash
# Run this on the dedicated privileged Docker0 notebook. This script never calls a model.
set -euo pipefail
umask 077
s=$(cd "$(dirname "$0")"; pwd)
cache=$(realpath "${1:?local phase1_4models cache with atlas, tools and venv}")
state=$(realpath -m "${2:?private output directory}")
mkdir -p "$state"
test -d "$state" && test "$(stat -c %a "$state")" = 700
backup=$(realpath "${3:?directory containing the independently frozen B archive}")
if [ -z "${P13A_CLEAN_START:-}" ]; then
    exec env -i HOME="$state" P13A_CLEAN_START=1 PYTHONDONTWRITEBYTECODE=1 \
      PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 \
      bash "$s/run_native.sh" "$cache" "$state" "$backup"
fi
test ! -e /var/run/docker.sock
test -e "$backup/manifest.json"
test -e "$backup/workspace.tar"
test "$(id -u)" = 0
exec 9>"$state/instance.lock"
flock -n 9
if [ -f "$state/series/done.json" ] && grep -q '"oracle3": true' "$state/series/done.json";then
  echo 'This series is complete.'
  exit 0
fi
if [ ! -f "$state/engine.pid" ]; then
  python3 -IB "$s/inspect_host.py" >"$state/before.json"
  unshare -m --propagation private bash "$s/engine.sh" "$state" "$cache" \
    </dev/null >"$state/engine.log" 2>&1 9>&- &
  launcher=$!
  while [ ! -e "$state/ready" ]; do kill -0 "$launcher"; sleep 2; done
fi
pid=$(cat "$state/engine.pid")
[[ "$pid" =~ ^[1-9][0-9]+$ ]] && grep -aFq "$s/engine.sh" "/proc/$pid/cmdline" || exit 3
test -e "$state/ready"
if [ ! -e "$state/delegation" ] && [ -z "$(cat /sys/fs/cgroup/cgroup.subtree_control)" ]; then
  bash "$s/delegate.sh" enable
  touch "$state/delegation"
fi
source "$state/engine.env"
export PYTHONNOUSERSITE=1 TMPDIR="$(cat "$state/directory")/store"
cd "$state"
nsenter -t "$pid" -m -- "$cache/.venv/bin/python" -Bu "$s/native.py" "$state/series" "$cache/atlas" "$backup" 2>&1 | tee -a "$state/experiment.log"
touch "$state/stop"
while kill -0 "$pid" 2>/dev/null && ! grep -q '^State:.*Z' "/proc/$pid/status";do sleep 1;done
if [ -e "$state/delegation" ];then bash "$s/delegate.sh" restore;fi
