#!/bin/bash
set -eu
cd "$(dirname "$0")"
export APT_CONFIG="$PWD/tools/apt/local.conf"
apt-get -y -d --reinstall install bc libelf-dev libssl-dev libcap-dev cpio socat
for f in "$PWD"/tools/apt/archives/{bc,libelf-dev,libssl-dev,libcap-dev,cpio,socat}_*.deb; do dpkg-deb -x "$f" tools/host; done
