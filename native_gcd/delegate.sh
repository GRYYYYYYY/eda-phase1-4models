#!/bin/bash
# Standard cgroup v2 DinD delegation on an otherwise idle dedicated instance.
# A leaf for the notebook's existing processes has no limits of its own.
set -euo pipefail
cd /sys/fs/cgroup
leaf=p13a-notebook
case "$1" in
enable)
  test -w cgroup.subtree_control
  test "$(cat /proc/self/cgroup | head -1)" = "0::/" || test -d "$leaf"
  test ! -e "$leaf" || { cat cgroup.subtree_control; exit 0; }
  test -z "$(cat cgroup.subtree_control)"
  test -z "$(find . -mindepth 1 -maxdepth 1 -type d ! -name docker -print -quit)"
  mkdir "$leaf"
  for n in {1..10}; do
    while read -r pid; do
      if [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then echo "$pid" >"$leaf/cgroup.procs" 2>/dev/null || true; fi
    done <cgroup.procs
    if echo '+cpu +io +memory +pids' >cgroup.subtree_control; then break; fi
    sleep .1
  done
  cat cgroup.subtree_control
  test -e "$leaf/cpu.max" && test -e "$leaf/memory.max" && test -e "$leaf/pids.max"
  ;;
restore)
  test -d "$leaf"
  test -z "$(find . -mindepth 1 -maxdepth 1 -type d ! -name "$leaf" ! -name docker -print -quit)"
  # BuildKit can leave a child even after both dockerd and containerd exit.
  # Only remove idle known cgroups. Unknown or populated descendants block restore.
  if test -d docker; then
    grep -qx 'populated 0' docker/cgroup.events
    if test -d docker/buildkit; then rmdir docker/buildkit; fi
    rmdir docker
  fi
  # runc can enable other controllers while creating a container.
  # enable required an empty subtree_control on entry.
  flags=()
  for c in $(cat cgroup.subtree_control); do flags+=("-$c"); done
  if [ "${#flags[@]}" -gt 0 ];then echo "${flags[*]}" >cgroup.subtree_control;fi
  for n in {1..10}; do
    while read -r pid; do
      if [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then echo "$pid" >cgroup.procs 2>/dev/null || true; fi
    done <"$leaf/cgroup.procs"
    if rmdir "$leaf"; then break; fi
  done
  test ! -e "$leaf"
  ;;
*) exit 2;;
esac
