#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(cat tools/work)
root=$PWD/..
cd ..
source env.sh
python -c 'from core import verify;verify()'
cd "$root/cpu_docker"
d=$(mktemp -d "$work/staging.XXXXXXXX")
mkdir -p "$d/atlas/tasks/spec2gds/digital"
python_root=$(python -c 'import sys; print(sys.base_prefix)')
[[ $python_root == "$ROOT"/.tools/python/* ]]
cp -aL "$python_root" "$d/python"
cp -a ../.venv/lib/python3.12/site-packages "$d/packages"
cp -a ../atlas/adapters "$d/atlas/"
cp -a ../atlas/tasks/spec2gds/digital/{gcd,axis-arb-mux,dds,i2c} "$d/atlas/tasks/spec2gds/digital/"
python stage_reference.py "$d"
cp -a ../.tools/orfs "$d/blobs"
cp ../evidence/{orfs,amd64}.json "$d/"
python - "$d" <<'PY'
from pathlib import Path
import json,sys,hashlib
base=Path(sys.argv[1]);header=(base/'orfs.json').read_bytes()
assert hashlib.sha256(header).hexdigest()=='05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045'
raw=(base/'amd64.json').read_bytes()
assert hashlib.sha256(raw).hexdigest()==json.loads(header)['manifests'][0]['digest'][7:]
m=json.loads(raw)
for l in [m['config']]+m['layers']:
 p=base/'blobs'/l['digest'][7:]
 with p.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==p.name
print('Verified base image and 4 task inputs',flush=True)
PY
truncate -s 6G "$work/inputs.new";mkfs.ext4 -m0 -q -F -d "$d" "$work/inputs.new";mv "$work/inputs.new" "$work/inputs.ext4"
python - "$d" "$work" <<'PY'
import shutil,sys,pathlib
p=pathlib.Path(sys.argv[1])
assert p.parent==pathlib.Path(sys.argv[2]) and p.name.startswith("staging.")
shutil.rmtree(p)
PY
