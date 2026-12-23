#!/bin/bash
# Install only a completely built, powered-off cache. Keep the old data disk.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
work=$(cat tools/work)
exec 6>"$work/cache.lock"
flock -n 6
exec 5>"$work/lock"
flock -n 5
test -s "$work/inputs.ext4" && test -s "$work/docker.xfs"
key=$(sha256sum "$work/inputs.ext4" guest/prebuild.py tools/linux tools/versions/docker-compose-plugin@2.32.4/usr/libexec/docker/cli-plugins/docker-compose tools/engine/bin/dockerd | sha256sum |cut -d' ' -f1)
if [ -f "$work/cache.key" ] && [ "$(cat "$work/cache.key")" = "$key" ];then
    echo 'Build cache is current'
    exit 0
fi
receipt=$(mktemp "evidence/cache-$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")
echo "Cache log: $receipt"
bash warm.sh >"$receipt" 2>&1
seed=$(sed -n 's/^Cache ready: //p' "$receipt")
[[ "$seed" == /tmp/p1-prebuild.????????/guest-env/disk && ! -e "$seed/atlas/pid" ]]
test "$(grep -c '^CACHED ' "$receipt")" = 4
grep -q 'CHECK_RC=0' "$receipt"
grep -q 'Native Overlay Diff: true' "$receipt"
test -s "$seed/docker.xfs"
test ! -e "$work/$(basename "$receipt").previous"
ln "$work/docker.xfs" "$work/$(basename "$receipt").previous"
mv "$seed/docker.xfs" "$work/docker.xfs"
echo "$key" >"$work/cache.key"
echo 'Installed four prebuilt images'
