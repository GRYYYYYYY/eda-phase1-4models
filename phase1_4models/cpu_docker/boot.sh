#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(cat tools/work)
cd "$work"
exec 9>lock;flock -n 9
ulimit -c 0
args=()
if [ "$#" -gt 0 ];then args+=("ubd3r=$work/inputs.ext4");fi
case "${1:-}" in ""|mode=prebuild|mode=smoke|mode=bridge|mode=gcd|mode=gcd-oracle|mode=rest|mode=all|mode=axis-arb-mux|mode=dds|mode=i2c) ;; *) exit 2;; esac
[ "$#" -le 1 ]
redirect=1;cpus=16
case "${1:-}" in mode=prebuild) redirect=0;cpus=4;; mode=bridge) redirect=0;; esac
export TMPDIR="$work" HOME="$work"
exec env -i PATH=/usr/bin:/bin HOME="$work" TMPDIR="$work" "$OLDPWD/tools/linux" "umid=atlas" "uml_dir=$work/" "ubd0=$work/root.ext4" "ubd1=$work/out.ext4" "ubd2=$work/docker.xfs" "${args[@]}" root=/dev/ubda rw "mem=${MEM:-34G}" "ncpus=$cpus" seccomp=on "overlay.redirect_dir=$redirect" con=null con0=fd:0,fd:1 ssl=null init=/boot.sh quiet panic=1 "$@"
