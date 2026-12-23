#!/bin/bash
# An independent ephemeral Docker test, no benchmark inputs or network.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
root=$PWD
sandbox=$(mktemp -d /tmp/p1-tiny.XXXXXXXX)
echo "$sandbox"
mkdir "$sandbox"/{tools,guest}
echo "$sandbox" > "$sandbox/tools/work"
for f in linux engine versions host;do ln -s "$root/tools/$f" "$sandbox/tools/$f";done
cp boot.sh prepare.sh "$sandbox"
cp guest/boot.sh "$sandbox/guest"
cat > "$sandbox/guest/run-check.sh" <<'GUEST'
#!/bin/bash
set -euo pipefail
mkdir -p /tmp/basic
cd /tmp/basic
cp /bin/busybox .
printf 'FROM scratch\nCOPY busybox /busybox\nRUN ["/busybox","true"]\n' >Dockerfile
docker build --network=none --progress plain -t cpu-check .
docker run --rm --network=none --pids-limit 4096 --cpus=16 --memory=24576m cpu-check /busybox sh -ec '
  /busybox df -k /
  test "$(/busybox df -k / | /busybox tail -1 | /busybox tr -s " " | /busybox cut -d" " -f2)" = 31457280
  cd /sys/fs/cgroup
  /busybox cat cpu.max memory.max pids.max cpu.stat /proc/net/dev
  test "$(/busybox cat memory.max)" = 25769803776
  test "$(/busybox cat pids.max)" = 4096
  test "$(/busybox cat cpu.max)" = "1600000 100000"
  test "$(/busybox ls /sys/class/net)" = lo'
docker run --rm --network=none --storage-opt size=16M cpu-check /busybox sh -ec '
  /busybox df -k /
  test "$(/busybox df -k / | /busybox tail -1 | /busybox tr -s " " | /busybox cut -d" " -f2)" = 16384
  /busybox dd if=/dev/zero of=/first bs=1M count=8
  if /busybox cp /first /second 2>/dev/shm/tmp-error; then exit 1; fi
  /busybox cat /dev/shm/tmp-error
  /busybox grep -qiE "quota exceeded|No space left on device" /dev/shm/tmp-error'
df -k /var/lib/docker
test "$(df -k /var/lib/docker | tail -1 | tr -s " " | cut -d" " -f4)" -gt 31457280
echo 'tiny-check-ok'
GUEST
sed -i 's/if \[ -e \/dev\/ubdd \]; then/if true; then/;s/mount -o ro \/dev\/ubdd \/inputs \&\& //' "$sandbox/guest/boot.sh"
cd "$sandbox"
bash prepare.sh
MEM=34G bash boot.sh | tee "$sandbox/console.log"
grep -q "^tiny-check-ok" "$sandbox/console.log"
grep -q "^CHECK_RC=0" "$sandbox/console.log"
