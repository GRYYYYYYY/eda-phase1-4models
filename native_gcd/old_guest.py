"""Bootstrap a measurement inside the existing private, NIC-less baseline guest."""

import json
import os
import subprocess
import sys
from pathlib import Path

cfg = json.loads(Path("/params.json").read_text())
base = Path("/tmp/p13a")
base.mkdir(mode=0o700)
for name, data in cfg["programs"].items():
    assert Path(name).name == name
    (base / name).write_text(data)
os.environ.update(
    PYTHONPATH="/inputs/atlas/adapters:/inputs/packages",
    LITELLM_LOCAL_MODEL_COST_MAP="True",
    PYTHONDONTWRITEBYTECODE="1",
    LANG="C.UTF-8",
)
assert not Path("/inspire").exists()
if "resume_image" in cfg:
    os.environ["RESUME_IMAGE"] = cfg["resume_image"]
cmd = [
    sys.executable,
    "-Bu",
    str(base / cfg["main"]),
    "/inputs/atlas/tasks/spec2gds/digital/gcd",
    "/out/run",
]
if cfg["main"] == "recover_old.py":
    import base64
    import hashlib

    backup = base / "B"
    backup.mkdir(mode=0o700)
    data = base64.b64decode(cfg["archive"], validate=True)
    assert hashlib.sha256(data).hexdigest() == cfg["manifest"]["archive"]
    (backup / "workspace.tar").write_bytes(data)
    (backup / "manifest.json").write_text(json.dumps(cfg["manifest"]))
    cmd.append(str(backup))
sys.exit_code = subprocess.call(cmd, cwd=base)
if sys.exit_code:
    sys.exit(sys.exit_code)
print("DIAG_DONE", flush=True)
