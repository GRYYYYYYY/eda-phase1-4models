#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export APT_CONFIG="$PWD/tools/apt/local.conf"
apt-get -y -d --reinstall install xfsprogs
for f in "$PWD"/tools/apt/archives/{xfsprogs,liburcu*,libinih*,libaio*}_*.deb; do
  if [ -e "$f" ];then dpkg-deb -x "$f" tools/host;fi
done
export LD_LIBRARY_PATH="$PWD/tools/host/usr/lib/x86_64-linux-gnu:$PWD/tools/host/lib/x86_64-linux-gnu"
tools/host/sbin/mkfs.xfs -V
