#!/bin/bash
# A fresh private pair of VMs, using the validated Phase 1.1 cache inputs.
set -euo pipefail
umask 077
s=$(cd "$(dirname "$0")"; pwd)
v=$(dirname "$s")
export ORIG=$(realpath "${1:?supply the original phase1_4models cache directory}")
case "${2:-}" in
  micro) program=bench.py ;;
  recovery) program=recover_old.py ;;
  baseline) program=controls.py ;;
  *) echo 'Choose micro, baseline or recovery' >&2; exit 2 ;;
esac
d="$v/.private/$2"
mkdir -p "$v/.private"
mkdir -m700 "$d"
cd "$d"
/usr/bin/python3 -IBu "$s/prestage.py" .
/usr/bin/python3 -IBu "$s/stage_old.py" . "$program"
exec env -i ROOT="$(dirname "$v")" PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 /usr/bin/python3 -IBu vm.py trial1
