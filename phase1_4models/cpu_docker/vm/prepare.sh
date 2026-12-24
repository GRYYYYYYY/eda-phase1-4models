#!/bin/bash
# Run on the build node, reusing the previous cold Docker cache.
set -euo pipefail
umask 077
export B=$(cd "$(dirname "$0")" && pwd)
export P=$(cd "$B/../.." && pwd)
: "${T:?Set T to the prior CPU Docker tools directory}"
: "${V:?Set V to a NEW private shared evidence directory}"
[[ "$V" = /* && "$T" = /* ]]
mkdir -m 700 "$V"
: "${REMOTE:?Set REMOTE to the docker2-only QZ helper directory}"
cp -r "$REMOTE" "$V/remote"
if [[ ${P11_METADATA_ONLY:-0} == 1 ]]; then
  cp "$B/metadata_host.py" "$V/"
  cp /etc/ssl/certs/ca-certificates.crt "$V/trusted.crt"
fi
L=$(mktemp -d /tmp/atlasvm.XXXXXXXX)
echo "$L" >"$V/local"
cd "$L"
bash "$B/kernel.sh" >"$V/kernel.log" 2>&1
cp linux-7.4/arch/x86/boot/bzImage "$V/"
cp linux-7.4/.config "$V/kernel.config"
bash "$B/package.sh" >"$V/package.log" 2>&1
bash "$B/fs.sh"
bash "$B/root.sh" >"$V/root.log" 2>&1
cd "$V"
sha256sum root.tar fs.tar bzImage >boot.sha256
