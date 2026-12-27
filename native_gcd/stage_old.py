"""Prepare unmodified private VM harness inputs for the offline baseline."""

import json
import shutil
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
out = Path(sys.argv[1]).resolve()
scratch = Path((out / "scratch").read_text().strip())
assert scratch.parent == Path("/tmp") and scratch.name.startswith("co55-check-p13a-")
assert sys.argv[2] in ["controls.py", "bench.py", "recover_old.py"]
code = (here / "vm.py").read_text()
if sys.argv[2] != "controls.py":
    code = code.replace(
        "mode=controls overlay.redirect_dir=1", "mode=bridge overlay.redirect_dir=0"
    )
(out / "vm.py").write_text(code)
shutil.copyfile(here / "old_guest.py", out / "guest_check.py")
shutil.copyfile(here.parent / "docker0_check/inside.py", out / "inside.py")
files = [
    here / "controls.py",
    here / "build_meter.py",
    here.parent / "phase1_4models/gcd_guard.py",
    here.parent / "docker0_check/inputs.json",
]
if sys.argv[2] != "controls.py":
    files += (
        list((here / "flow").glob("*"))
        + [here / "bench.py", here / "measure.py", here / "recover_old.py"]
        + list((here.parent / "docker0_check/atlas_gcd_integration/design").glob("*"))
    )
cfg = {"main": sys.argv[2], "programs": {f.name: f.read_text() for f in files if f.is_file()}}
if sys.argv[2] == "recover_old.py":
    import base64
    import hashlib

    b = out.parent / "inputs/B"
    meta = json.loads((b / "manifest.json").read_text())
    archive = (b / "workspace.tar").read_bytes()
    assert hashlib.sha256(archive).hexdigest() == meta["archive"]
    assert meta["point"] == "8cb85fb5be476785a3248d5e246a39649e396b38f0693eea20b989e77c7770d5"
    cfg.update(archive=base64.b64encode(archive).decode(), manifest=meta)
if len(sys.argv) > 3:
    prev = out / sys.argv[3] / "raw/run/timing.jsonl"
    first = json.loads(prev.read_text().splitlines()[0])
    assert first["run"] == 1 and first["kind"] == "docker" and first["stage"] == "build"
    cfg["resume_image"] = first["image"]
(scratch / "params.json").write_text(json.dumps(cfg))
(out / "payload.json").write_text(json.dumps(cfg))
