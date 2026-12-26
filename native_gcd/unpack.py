"""Build a scratch ORFS tree from the pinned local blob store. Diagnostic only."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def verify(path, digest):
    with path.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == digest


def unpack(cache, env, root):
    assert __debug__ and root.parent == Path("/tmp") and root.name.startswith("p13a-")
    root.mkdir(mode=0o700)
    ver = "05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045"
    verify(cache / "evidence/orfs.json", ver)
    manifest = cache / "evidence/amd64.json"
    verify(manifest, "acba25acea89cb1b0d55cbbe38fcd018cf305813a7e095e034358bde0be0256b")
    for layer in json.loads(manifest.read_text())["layers"]:
        blob = cache / ".tools/orfs" / layer["digest"][7:]
        verify(blob, blob.name)
        print("verified", blob.name[:12], flush=True)
        subprocess.run(["tar", "--no-same-owner", "-xf", blob, "-C", root], check=True)
    finish(root, env)


def finish(root, env):
    for marker in root.rglob(".wh.*"):
        assert marker.relative_to(root).as_posix() in [
            "tmp/.wh.installer",
            "tmp/.wh.setup_compiler_wrappers.sh",
        ]
        old = marker.with_name(marker.name[4:])
        if old.is_dir():
            shutil.rmtree(old)
        else:
            old.unlink(missing_ok=True)
        marker.unlink()
    meta = json.loads(
        (Path(__file__).resolve().parents[1] / "docker0_check/inputs.json").read_text()
    )
    for k in ["dependencies/runtime_additions.tar.gz", "scaffold/setup.tcl", "constraint.sdc"]:
        verify(env / k, meta["context"][k])
    subprocess.run(
        [
            "tar",
            "--no-same-owner",
            "-xf",
            env / "dependencies/runtime_additions.tar.gz",
            "-C",
            root,
        ],
        check=True,
    )
    target = root / "app"
    target.mkdir(exist_ok=True)
    flow = root / "OpenROAD-flow-scripts/flow"
    for entry in ("scripts", "designs", "test", "docs", "tutorials", "util"):
        if (flow / entry).is_dir():
            shutil.rmtree(flow / entry)
    (flow / "Makefile").unlink(missing_ok=True)
    shutil.copytree(flow / "platforms/sky130hd", target / "pdk", symlinks=False)
    for k, name in [("scaffold/setup.tcl", "pdk/setup.tcl"), ("constraint.sdc", "constraint.sdc")]:
        shutil.copyfile(env / k, target / name)
        (target / name).chmod(0o444)
    (root / "etc/passwd").open("a").write("ic_atlas:x:2000:2000::/home/ic_atlas:/bin/bash\n")
    (root / "etc/group").open("a").write("ic_atlas:x:2000:\n")
    print("ready")


if __name__ == "__main__":
    os.umask(0o022)
    unpack(*[Path(k).resolve() for k in sys.argv[1:]])
