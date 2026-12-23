#!/bin/bash
set -euo pipefail
export PATH=/inputs/python/bin:$PATH PYTHONPATH=/inputs/atlas/adapters:/inputs/packages LITELLM_LOCAL_MODEL_COST_MAP=True PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8
cd /inputs/atlas
python3.12 -u /registry.py >/out/mirror.log 2>&1 &
mirror=$!
trap 'kill $mirror || :' EXIT
ref=openroad/orfs@sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045
python3.12 --version
sleep 1
kill -0 "$mirror" || { cat /out/mirror.log;exit 1; }
if ! docker image inspect "$ref" >/dev/null 2>&1; then
  docker pull "$ref" > /out/pull.log 2>&1 || { tail /out/pull.log;tail /out/mirror.log;exit 1; }
  tail /out/pull.log
fi
docker image inspect --format='{{.Id}} {{.RepoDigests}}' "$ref"
if grep -qw mode=prebuild /proc/cmdline;then
  python3.12 -u /prebuild.py
  exit 0
fi
docker run --rm --network none --pids-limit 4096 --cpus 16 --memory 24576m --entrypoint /bin/sh "$ref" -ec '
  cd /sys/fs/cgroup
  df -Pk /
  test "$(df -Pk / | tail -1 | tr -s " " | cut -d" " -f2)" = 31457280
  cat cpu.max memory.max pids.max /proc/net/dev
  test "$(cat memory.max)" = 25769803776
  test "$(cat pids.max)" = 4096
  test "$(cat cpu.max)" = "1600000 100000"
  test "$(ls /sys/class/net)" = lo'
echo "DOCKER_SMOKE_PASS"
python3.12 -c 'from importlib.metadata import version; print(version("harbor")); import ic_atlas_harbor.digital.runner'
if grep -qw mode=bridge /proc/cmdline; then
  cd /tmp
  python3.12 -u /bridge_test.py
else
  python3.12 -u /controls.py
fi
