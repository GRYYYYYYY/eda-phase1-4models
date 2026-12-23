#!/bin/bash
set -eu
cd "$(dirname "$0")"
d="$PWD/tools/apt"
mkdir -p "$d/lists/partial" "$d/archives/partial" tools/host
echo "deb https://archive.ubuntu.com/ubuntu jammy main universe" > "$d/sources.list"
echo "deb https://archive.ubuntu.com/ubuntu jammy-updates main" >> "$d/sources.list"
cat > "$d/local.conf" <<END
Dir::Etc::sourcelist "$d/sources.list";
Dir::Etc::sourceparts "-";
Dir::State::lists "$d/lists";
Dir::Cache "$d";
Dir::Cache::archives "$d/archives";
Dir::Etc::parts "-";
Dir::Etc::main "-";
Acquire::Languages "none";
APT::Sandbox::User "root";
APT::Install-Recommends "false";
Acquire::Retries "2";
END
export APT_CONFIG="$d/local.conf"
apt-get update
apt-get -y -d --reinstall install busybox-static
for f in "$d"/archives/busybox-static_*.deb; do dpkg-deb -x "$f" tools/host; done
