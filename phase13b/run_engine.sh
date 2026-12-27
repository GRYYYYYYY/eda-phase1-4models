#!/bin/bash
# One lease per notebook. No inherited auth, model route or Docker context.
set -euo pipefail
umask 077
s=$(cd "$(dirname "$0")";pwd)
state=$(realpath -m "${1:?state directory}")
cache=$(realpath "${2:?local cache}")
if [ "${P13B_CLEAN-}" != 1 ];then
 exec env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 P13B_CLEAN=1 PYTHONDONTWRITEBYTECODE=1 HOME="$state" bash "$s/run_engine.sh" "$state" "$cache"
fi
test "$(id -u)" = 0
exec 8>/run/ic-atlas-dind-notebook.lock
flock -n 8 || { echo INSTANCE_BUSY; exit 73; }
test ! -e /var/run/docker.sock
test -z "$(cat /sys/fs/cgroup/cgroup.subtree_control)"
test -z "$(find /sys/fs/cgroup -mindepth 1 -maxdepth 1 -type d -print -quit)"
test ! -e "$state"
mkdir -m700 "$state"
ng="$s/../native_gcd"
cd "$state"
echo "$$" >supervisor.pid
date +%s.%N >start
trap 'echo $? > supervisor.exit' EXIT
python3 -IB "$ng/inspect_host.py" >initial.json
python3 -IB -c 'import json; x=json.load(open("initial.json"));assert x["cgroup_rw"] and not x["dind_processes"] and not x["local_socket"]'
unshare -m --propagation private bash "$ng/engine.sh" "$state" "$cache" </dev/null >engine.log 2>&1 8>&- &
launcher=$!
while [ ! -e ready ];do kill -0 "$launcher";sleep 2;done
pid=$(cat engine.pid)
test "$pid" = "$launcher"
bash "$ng/delegate.sh" enable
touch delegation
source engine.env
export TMPDIR="$(cat directory)/store" PYTHONNOUSERSITE=1 P13A_NATIVE=1
date +%s.%N >engine.ready
rc=0
nsenter -t "$pid" -m -- "$cache/.venv/bin/python" -Bu "$s/prepare.py" "$state" "$cache/atlas" >prepare.log 2>&1 8>&- || rc=$?
echo "$rc" > prepare.exit
while [ ! -e stop ];do kill -0 "$pid";sleep 2;done
wait "$launcher"
bash "$ng/delegate.sh" restore
test "$(cat /proc/self/cgroup)" = '0::/'
test -z "$(cat /sys/fs/cgroup/cgroup.subtree_control)"
date +%s.%N >stopped
