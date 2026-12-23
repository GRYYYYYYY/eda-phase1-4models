#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
base=$PWD
if [ ! -f tools/work ] || [ ! -d "$(cat tools/work)" ];then mktemp -d /tmp/p1-engine.XXXXXXXX >tools/work;fi
work=$(cat tools/work)
r="$work/fs"
umask 022
mkdir -p "$r"/{root,bin,sbin,usr/bin,usr/sbin,usr/libexec/docker/cli-plugins,dev,proc,sys,run,etc,tmp,lib64,lib/x86_64-linux-gnu,var/lib,mnt,out,inputs,app}
chmod 755 "$r"
cp tools/host/bin/busybox "$r/bin"
for f in sh init mount mkdir sleep cat ln chmod ifconfig ip env date setsid grep awk head tail cut tar ls ps dd poweroff sync halt hostname find readlink sed mv cp tr touch timeout rm stat test kill uname; do ln -sfn busybox "$r/bin/$f";done
cp tools/engine/bin/* "$r/bin/"
cp tools/engine/root/usr/libexec/docker/docker-init "$r/bin/"
cp tools/engine/plugins/* "$r/usr/libexec/docker/cli-plugins/"
cp tools/versions/docker-compose-plugin@2.32.4/usr/libexec/docker/cli-plugins/docker-compose "$r/usr/libexec/docker/cli-plugins/docker-compose"
chmod 755 "$r"/bin/* "$r"/usr/libexec/docker/cli-plugins/*
for f in $(for x in tools/engine/bin/* tools/engine/plugins/* /bin/bash /usr/bin/env /usr/bin/python3; do ldd "$x" || true;done|awk '$3~/^\//{print $3}'|sort -u) /lib/x86_64-linux-gnu/lib{resolv,dl,pthread,util,m,rt,nss_files,nss_dns,gcc_s,stdc++}*.so.[0-9];do
 if [[ -f "$f" ]];then cp -L "$f" "$r/lib/x86_64-linux-gnu/";fi
done
cp -L /lib64/ld-linux-x86-64.so.2 "$r/lib64"
cp /bin/bash "$r/bin"
echo 'root:x:0:0:root:/root:/bin/sh' >"$r/etc/passwd"
printf 'root:x:0:\ntty:x:5:\ndocker:x:900:\n' >"$r/etc/group"
echo '127.0.0.1 localhost atlas' >"$r/etc/hosts"
echo 'hosts: files dns' >"$r/etc/nsswitch.conf"
touch "$r/etc/resolv.conf"
echo 'ID=ubuntu' >"$r/etc/os-release"
chmod 1777 "$r/tmp"
shopt -s nullglob
cp guest/*.py guest/*.sh "$r/"
if [ -e guest/bridge_test.py ] && [ ! -e guest/adapters.py ];then cp ../adapters.py ../relay.py "$r/";fi
chmod 755 "$r/boot.sh"
if [[ ! -e "$work/out.ext4" ]];then truncate -s 8G "$work/out.ext4";mkfs.ext4 -q -F -m0 "$work/out.ext4"; fi
if [[ ! -e "$work/docker.xfs" ]];then
  truncate -s 64G "$work/docker.new"
  LD_LIBRARY_PATH="$PWD/tools/host/usr/lib/x86_64-linux-gnu:$PWD/tools/host/lib/x86_64-linux-gnu" tools/host/sbin/mkfs.xfs -K -q -f "$work/docker.new"
  mv "$work/docker.new" "$work/docker.xfs"
fi
chmod 600 "$work/out.ext4" "$work/docker.xfs"
truncate -s 2G "$work/root.new";mkfs.ext4 -m0 -q -F -d "$r" "$work/root.new";mv "$work/root.new" "$work/root.ext4"
chmod 600 "$work/root.ext4"
