#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p evidence raw reports configs .tools
pin=f3bbecdc3f7805ac51711cc6afc59c52d3067754
(cd ../EDA_Phase1_4Models; sha256sum --check SHA256SUMS; python3 -B plan.py)
if [[ ! -d atlas/.git ]]; then
 git clone --no-checkout --filter=blob:none https://github.com/UniPat-AI/IC-ATLAS.git atlas
 git -C atlas sparse-checkout init --cone
 git -C atlas sparse-checkout set adapters tasks/spec2gds/digital/{gcd,axis-arb-mux,dds,i2c}
 git -C atlas checkout --detach "$pin"
fi
python3 -B ../EDA_Phase1_4Models/plan.py --checkout "$PWD/atlas"
test -z "$(git -C atlas status --porcelain)"
export UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_CACHE_DIR="$PWD/.tools/cache" UV_SYSTEM_CERTS=true UV_LINK_MODE=copy
if [[ ! -x .tools/uv ]]; then
 curl -fsSL --retry 3 https://files.pythonhosted.org/packages/82/2e/71128f4d8235d7d82560f0c9ab305f26880a2122e4402f464dff7aae14f1/uv-0.14.0-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl -o .tools/uv.zip
 echo 'db600d1278ae358b79cad74f956e1e147a9d234303dbf67c2749bb9f0446bb66  .tools/uv.zip'|sha256sum -c -
 unzip -p .tools/uv.zip '*/scripts/uv' >.tools/uv
 chmod 700 .tools/uv
fi
if [[ ! -x .venv/bin/python ]]; then .tools/uv venv --python 3.12; fi
if [[ -f requirements.lock ]]; then .tools/uv pip install -r requirements.lock; else .tools/uv pip install 'harbor==0.21.0'; .tools/uv pip freeze > requirements.lock; fi
.venv/bin/python -V
