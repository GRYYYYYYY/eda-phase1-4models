"""Offline instruction-set diagnostic only. No Docker or grading in this path."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

here = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(root, dest, mode, index, backup):
    assert __debug__ and mode in ["recovery", "version"]
    dest.mkdir(mode=0o700)
    app = dest / "app"
    tmp = dest / "tmp"
    for d in [tmp, app, app / "flow", app / "out", app / "src", app / "tb"]:
        d.mkdir()
    shutil.copyfile(root / "app/constraint.sdc", app / "constraint.sdc")
    shutil.copytree(here / "flow", app / "flow", dirs_exist_ok=True)
    if mode == "recovery":
        meta = json.loads((backup / "manifest.json").read_text())
        assert digest(backup / "workspace.tar") == meta["archive"]
        (app / "flow/members.json").write_text(json.dumps(meta["files"]))
        with tarfile.open(backup / "workspace.tar") as tar:
            for info in tar:
                assert info.isfile() and info.name in meta["files"]
                target = dest / info.name
                assert target.resolve().is_relative_to(dest) and info.name.split("/")[0] in (
                    "app",
                    "tmp",
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(info).read())
        assert digest(app / "constraint.sdc") == meta["files"]["app/constraint.sdc"]
    shutil.copyfile(here / "measure.py", app / "flow/measure.py")
    cmds = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--uid",
        "2000",
        "--gid",
        "2000",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        str(root),
        "/",
        "--dev",
        "/dev",
        "--bind",
        str(app),
        "/app",
        "--ro-bind",
        str(root / "app/pdk"),
        "/app/pdk",
        "--bind",
        str(tmp),
        "/tmp",
        "--chdir",
        "/app",
    ]
    if mode == "version":
        cmds += [
            "bash",
            "flow/orfs.sh",
            "bash",
            "-ec",
            'id; python3 -IB -c "import socket;print(socket.if_nameindex())"; openroad -version; yosys -V; klayout -v; iverilog -V | head -1',
        ]
    else:
        cmds += ["python3", "-IBu", "flow/measure.py", mode, str(index)]
    env = dict(
        PATH="/usr/local/bin/wrapped-cc:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        LANG="C.UTF-8",
        HOME="/tmp",
        PYTHONDONTWRITEBYTECODE="1",
    )
    rc = subprocess.run(
        ["taskset", "-c", ",".join(map(str, sorted(os.sched_getaffinity(0))[:16])), *cmds],
        env=env,
        stdin=subprocess.DEVNULL,
    )
    sys.exit(rc.returncode)


if __name__ == "__main__":
    run(
        Path(sys.argv[1]).resolve(),
        Path(sys.argv[2]).resolve(),
        sys.argv[3],
        int(sys.argv[4]),
        Path(sys.argv[5]).resolve(),
    )
