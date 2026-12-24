#!/bin/bash
set -eu
mkdir -p fs/lib
cp -L /lib64/ld-linux-x86-64.so.2 fs/loader
for name in mke2fs e2fsck debugfs;do
 cp -L /usr/sbin/$name fs/
 ldd /usr/sbin/$name |awk '$3~/^\//{print $3}'|xargs cp -L -t fs/lib
done
cp /etc/mke2fs.conf fs/
cp qemu/usr/lib/x86_64-linux-gnu/qemu/accel-tcg-x86_64.so fs/
tar cf "$V/fs.tar" fs
