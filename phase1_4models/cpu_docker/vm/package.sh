#!/bin/bash
# Run in an empty private build directory. Only the cold Docker cache is copied.
set -euo pipefail
umask 077
L=$PWD
mkdir -p apt/archives/partial qemu bin/lib bin/bios
sed "s|$T/apt/archives|$L/apt/archives|;s|Cache \"$T/apt\"|Cache \"$L/apt\"|" "$T/apt/local.conf" >apt/local.conf
APT_CONFIG="$L/apt/local.conf" apt-get -d -y install qemu-system-x86 seabios nftables iproute2
for f in apt/archives/*.deb;do dpkg-deb -x "$f" qemu;done
sha256sum apt/archives/*.deb > "$V/packages.sha256"
cp qemu/usr/bin/qemu-system-x86_64 bin/qemu
cp -L /lib64/ld-linux-x86-64.so.2 bin/loader
LD_LIBRARY_PATH=$L/qemu/usr/lib/x86_64-linux-gnu:$L/qemu/lib/x86_64-linux-gnu ldd bin/qemu |awk '$3~/^\//{print $3}'|xargs cp -L -t bin/lib
cp qemu/usr/share/seabios/bios-256k.bin qemu/usr/share/qemu/{linuxboot*,kvmvapic.bin} bin/bios
bin/loader --library-path bin/lib bin/qemu --version
tar cf "$V/bin.tar" bin
work=$(cat "$T/work")
exec 9<"$work/lock";flock -n 9
test ! -e "$work/atlas/pid"
test -s "$work/cache.key"
tar cSf "$V/cache.tar.part" -C "$work" docker.xfs inputs.ext4
mv "$V/cache.tar.part" "$V/cache.tar"
cd "$V"; sha256sum bin.tar cache.tar >disks.sha256
