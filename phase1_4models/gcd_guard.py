"""Versioned GCD build and solver-side input checks, independent of model clients."""
from pathlib import Path
import hashlib
import json
import shlex
import shutil

DOCKERFILE = "41754b5810f79695574f7c10462b7b155ac5c8f1346a98df7969ebe07605674b"
INPUTS = {
    "functional.md": "05284c6bb041e64924813579b1787afd8ce516b2a72e44f03821648517acd641",
    "interface.md": "33d43009f10251c8de4a8b7211b40645534d07c3f3d2a3cef40d32b9b7084375",
    "ir_supply.json": "b80aef116a6b9b11100dbf75a999880314c7bda41c68a361617ce1979b64a3a9",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage_environment(source, dest):
    """Use only a fresh sibling copy. All task files outside environment stay unchanged."""
    source, dest = Path(source).resolve(), Path(dest).absolute()
    if dest.resolve().is_relative_to(source) or any(p.is_symlink() for p in source.rglob('*')):
        raise ValueError("invalid build context")
    original = source / "Dockerfile"
    if sha(original) != DOCKERFILE or {p.name: sha(p) for p in (source/"spec").iterdir()} != INPUTS:
        raise ValueError("unrecognized GCD inputs")
    marker = "COPY --chmod=0644 spec/ /app/spec/\n"
    text = original.read_text()
    if text.count(marker) != 1:
        raise ValueError("COPY mismatch")
    shutil.copytree(source, dest)
    target = dest / "Dockerfile"
    target.write_text(text.replace(marker, marker + "RUN chmod 0555 /app/spec\n"))
    return dict(original=DOCKERFILE, candidate=sha(target), spec=INPUTS)


# Executed by ic_atlas, without printing contents or propagating the spec to any other user.
CHECK = r"""
import os, hashlib, stat, sys
from pathlib import Path
p=Path('/app/spec')
if os.getuid()!=2000: sys.exit('solver_uid')
if not stat.S_ISDIR(p.lstat().st_mode) or p.stat().st_uid!=0 or os.access(p,os.W_OK):
    sys.exit('spec_directory')
if not os.access(p,os.R_OK|os.X_OK): sys.exit('spec_not_searchable')
if set(os.listdir(p))!=set(expected): sys.exit('spec_names')
for name, digest in expected.items():
    f=p/name
    if not stat.S_ISREG(f.lstat().st_mode) or f.stat().st_uid!=0 or os.access(f,os.W_OK):
        sys.exit('spec_permissions')
    if hashlib.sha256(f.read_bytes()).hexdigest()!=digest: sys.exit('spec_digest')
for name in ('src','flow','tb','out'):
    if not os.access('/app/'+name,os.W_OK|os.X_OK): sys.exit('workdir_access')
for name in ('/tests','/solution','/auth','/inputs','/var/run/docker.sock'):
    if os.access(name,os.R_OK): sys.exit('isolation')
if os.listdir('/sys/class/net')!=['lo']: sys.exit('network')
"""


def check_command():
    code = "expected="+json.dumps(INPUTS)+"\n"+CHECK
    tools = 'source /OpenROAD-flow-scripts/env.sh >/dev/null 2>&1 && openroad -version >/dev/null && yosys -V >/dev/null'
    return "/usr/bin/python3 -I -c "+shlex.quote(code)+" && /bin/bash -c "+shlex.quote(tools)


async def require_inputs(environment, slot):
    if slot['design'] != 'gcd':
        raise RuntimeError("candidate limited to GCD")
    check = await environment.exec(command=check_command(),cwd="/app",user="ic_atlas",timeout_sec=90)
    if check.return_code != 0:
        raise RuntimeError("GCD input or EDA preflight failed before model launch")
