#!/bin/bash
set -euo pipefail
L=$PWD
r=$(mktemp -d "$L/root.XXXXXX")
cd "$P"
source env.sh
python -c 'import core;core.verify()'
cp -a "$(cat "$T/work")/fs/." "$r/"
chmod 755 "$r"
mkdir -p "$r/repo/phase1_4models/cpu_docker/guest"
m="$r/repo/phase1_4models"
cp -a ../EDA_Phase1_4Models "$r/repo/"
cp -a core.py platform_check.py calibrate.py requirements.lock "$m/"
cp cpu_docker/stage_reference.py "$m/cpu_docker/"
cp cpu_docker/guest/controls.py "$m/cpu_docker/guest/"
mkdir -p "$m/atlas"
tar -C atlas --exclude=.git/config --exclude=.git/hooks --exclude=.git/logs -cf - . | tar -C "$m/atlas" -xf -
git -C "$m/atlas" config core.repositoryformatversion 1
git -C "$m/atlas" config core.filemode true
git -C "$m/atlas" config extensions.worktreeConfig true
git -C "$m/atlas" status --porcelain
mkdir "$m/raw"
ln -s /out/trials "$m/raw/calibration"
cp adapters.py relay.py cpu_docker/guest/{bridge_test.py,registry.py} "$r/"
cp /usr/bin/git .tools/bwrap "$r/usr/bin/"
for f in $(ldd /usr/bin/git .tools/bwrap|awk '$3~/^\//{print $3}'|sort -u);do cp -L "$f" "$r/lib/x86_64-linux-gnu/"; done
source "$B/network.sh"
cp -a "$r/lib" "$r/usr/lib"
cp -a "$r/lib64" "$r/usr/lib64"
cp /usr/bin/true "$r/usr/bin/"
sed -e 's/ubd/vd/g' -e 's/seq 1 40/seq 1 180/' -e 's/hostname atlas/hostname docker2-vm/' cpu_docker/guest/boot.sh >"$r/boot.sh"
chmod 755 "$r/boot.sh"
sed '/^if grep -qw mode=bridge/,$d' cpu_docker/guest/run-check.sh >"$r/run-check.sh"
cat "$B/check.sh" >>"$r/run-check.sh"
cd "$L"
truncate -s 3G root.new
mkfs.ext4 -m0 -q -F -d "$r" root.new
tar cSf "$V/root.tar.new" root.new
mv "$V/root.tar.new" "$V/root.tar"
sha256sum "$V/root.tar"
