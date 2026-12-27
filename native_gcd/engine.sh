#!/bin/bash
# Invoke through unshare -m --propagation private, from an empty, dedicated notebook.
set -euo pipefail
umask 077
s=$(cd "$(dirname "$0")"; pwd)
d=$(realpath "$1")
cache=$(realpath "$2")
p=$(mktemp -d /tmp/p13a-dind-XXXXXXXX)
test "$(id -u)" = 0
test ! -S /var/run/docker.sock
test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test "$(cat /sys/module/overlay/parameters/redirect_dir)" = Y
test ! -e "$d/engine.env"
ulimit -c 0
mkdir -p "$p"/{bin,config/cli-plugins,home,exec,run,mirror,store}
echo "$p" >"$d/directory"
echo "$$" >"$d/engine.pid"
export HOME="$p/home" DOCKER_CONFIG="$p/config" DOCKER_BUILDKIT=1 GOMAXPROCS=4
export PATH="$p/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export DOCKER_HOST="unix://$p/run/docker.sock"
for v in HOME DOCKER_CONFIG DOCKER_BUILDKIT GOMAXPROCS PATH DOCKER_HOST; do
  printf 'export %s=%q\n' "$v" "${!v}" >>"$d/engine.env"
done
tools=$cache/cpu_docker/tools
cd "$tools"
for f in engine/bin/*; do install -m 700 "$f" "$p/bin/"; done
install -m 700 engine/plugins/docker-buildx versions/docker-compose-plugin@2.32.4/usr/libexec/docker/cli-plugins/docker-compose "$DOCKER_CONFIG/cli-plugins/"
cd "$p"
while read -r digest file; do
  case "$file" in engine/bin/*) copy="bin/${file##*/}";; *) copy="config/cli-plugins/${file##*/}";; esac
  echo "$digest  $copy"
done <"$s/engine.sha256" | sha256sum -c -
cp "$cache"/evidence/{orfs,amd64}.json mirror/
ln -s "$cache/.tools/orfs" mirror/blobs
echo "05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045  mirror/orfs.json" | sha256sum -c -
echo "acba25acea89cb1b0d55cbbe38fcd018cf305813a7e095e034358bde0be0256b  mirror/amd64.json" | sha256sum -c -
sed 's|pathlib.Path("/inputs")|pathlib.Path("mirror")|' "$s/../phase1_4models/cpu_docker/guest/registry.py" >mirror.py
python3 -IBu mirror.py >"$d/mirror.log" 2>&1 &
mirror=$!
daemon=
cleanup(){
  if [ -n "$daemon" ]; then kill "$daemon" 2>/dev/null || true; wait "$daemon" || true; fi
  kill "$mirror" 2>/dev/null || true
  wait "$mirror" || true
}
trap cleanup EXIT
# Kernel-backed overlay2 in a private mount namespace. No disk image or loop device.
mount -t tmpfs -o mode=700,size=64G tmpfs "$p/store"
mkdir -p "$p/store/docker"
cat /sys/fs/cgroup/{cgroup.type,cgroup.controllers,cgroup.subtree_control}
echo '{}' >"$p/daemon.json"
kill -0 "$mirror"
dockerd --host="$DOCKER_HOST" --pidfile="$p/run/dockerd.pid" --config-file="$p/daemon.json" \
  --exec-root="$p/exec" --data-root="$p/store/docker" --iptables=false --ip6tables=false --bridge=none \
  --ip-forward=false --ip-masq=false --storage-driver=overlay2 --registry-mirror=http://127.0.0.1:5000 >"$d/daemon.log" 2>&1 &
daemon=$!
for i in $(seq 1 90); do
  if docker info >/dev/null 2>&1; then break; fi
  kill -0 "$daemon"
  sleep 1
done
docker version --format '{{.Server.Version}}'
docker compose version
docker buildx version
python3 -IB "$s/inspect_host.py" >"$d/engine.json"
base=openroad/orfs@sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045
time docker pull --platform linux/amd64 "$base" >"$d/pull.log" 2>&1
docker inspect --format '{{.Id}}' "$base"
echo 'ENGINE_READY'
echo 1 > "$d/ready"
while [ ! -e "$d/stop" ]; do
  kill -0 "$daemon"
  sleep 3
done
