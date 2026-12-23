#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
src="$PWD/tools/linux-7.4.tar.xz"
if [ ! -f "$src" ]; then
 curl -fsSL --retry 3 --max-time 420 https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.4.tar.xz -o "$src.part"
 mv "$src.part" "$src"
fi
echo "59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6  $src"|sha256sum -c -
d=$(mktemp -d /tmp/atlas-kernel.XXXXXXXX)
echo "$d" >tools/kernel-workdir
tar -xJf "$src" -C "$d"
