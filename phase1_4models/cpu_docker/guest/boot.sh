#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin HOME=/root LANG=C
/bin/busybox --install -s /bin 2>/dev/null
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t tmpfs tmpfs /run
mount -t tmpfs -o mode=1777 tmpfs /tmp
export GOMAXPROCS=4
mkdir -p /dev/pts /dev/shm /sys/fs/cgroup /var/lib/docker
mount -t devpts devpts /dev/pts
mount -t tmpfs tmpfs /dev/shm
mount -t cgroup2 none /sys/fs/cgroup
ln -s /proc/self/fd /dev/fd
ln -s /proc/self/fd/0 /dev/stdin
ln -s /proc/self/fd/1 /dev/stdout
ln -s /proc/self/fd/2 /dev/stderr
hostname atlas
ip link set lo up
echo '===p1 boot==='
cat /proc/cmdline; uname -a;ls -l /dev/ubd*;cat /sys/fs/cgroup/cgroup.controllers
mount /dev/ubdb /out || { echo OUT_MOUNT_FAILED;poweroff -f; exit 1; }
mount -t xfs -o pquota /dev/ubdc /var/lib/docker || { echo XFS_MOUNT_FAILED;poweroff -f;exit 1; }
grep " /var/lib/docker " /proc/mounts
echo "overlay.redirect_dir=$(cat /sys/module/overlay/parameters/redirect_dir)"
expected=Y
if grep -Eq 'mode=(bridge|prebuild)( |$)' /proc/cmdline;then expected=N;fi
grep -qx "$expected" /sys/module/overlay/parameters/redirect_dir || { echo REDIRECT_UNAVAILABLE;poweroff -f;exit 1; }
echo '===p1 docker==='
export DOCKER_HOST=unix:///run/docker.sock DOCKER_BUILDKIT=1
ln -s /run /var/run
dockerd --host=unix:///run/docker.sock --iptables=false --ip6tables=false --ip-forward=false --ip-masq=false --bridge=none --storage-driver=overlay2 --storage-opt overlay2.size=30G --registry-mirror=http://127.0.0.1:5000 >/out/engine.log 2>&1 &
daemon=$!
for i in $(seq 1 40);do [ -S /run/docker.sock ] && docker info >/dev/null 2>&1 && break; kill -0 "$daemon" 2>/dev/null || break;sleep 1;done
docker info
docker compose version
docker buildx version
tail -n 20 /out/engine.log
if [ -e /dev/ubdd ]; then
 mount -o ro /dev/ubdd /inputs && /bin/bash /run-check.sh
 echo "CHECK_RC=$?"
 tail -n 10 /out/engine.log
fi
sleep 2
kill "$daemon" 2>/dev/null
wait "$daemon"
echo '===p1 shutdown==='
sync
umount /out
umount /var/lib/docker
poweroff -f
