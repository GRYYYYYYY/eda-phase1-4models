#!/bin/bash
# Use only the already-verified private engine; never fall back to a system socket.
set -euo pipefail
umask 077
if [[ "${P13B_JOB_CLEAN-}" != 1 ]]; then
 exec env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 P13B_JOB_CLEAN=1 PYTHONDONTWRITEBYTECODE=1 bash "$0" "$@"
fi
s=$(cd "$(dirname "$0")";pwd)
state=$(realpath "$1")
cache=$(realpath "$2")
op=$3
shift 3
cd "$state"
test -e ready && test ! -e stop || exit 3
pid=$(cat engine.pid)
[[ "$pid" =~ ^[1-9][0-9]+$ ]] && grep -aFq 'native_gcd/engine.sh' "/proc/$pid/cmdline" || exit 3
exec 7>job.lock
flock -n 7 || exit 73
source engine.env
export TMPDIR="$(cat directory)/store" PYTHONNOUSERSITE=1 P13A_NATIVE=1
case "$op" in
 check) mod=check_cli.py;;
 normal|truncated) mod=run_fixture.py;;
 snapshot) mod=read_copy.py;;
 prepare) mod=prepare.py;;
 noop) mod=run_noop.py;;
 images) mod=verify_images.py;;
 poststa) mod=post_sta.py;;
 *) exit 4;;
esac
if [ "$op" != prepare ] && [ "$op" != check ];then test -s built;fi
if [ "$op" = prepare ]; then
  nsenter -t "$pid" -m -- "$cache/.venv/bin/python" -Bu "$s/$mod" "$state" "$cache/atlas"
else
  nsenter -t "$pid" -m -- "$cache/.venv/bin/python" -Bu "$s/$mod" "$state" "$op" "$@"
fi
