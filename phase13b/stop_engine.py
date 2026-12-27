"""Release this notebook's private engine only when the last job and containers are gone."""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def release(e):
    assert __debug__ and e.is_absolute() and e == e.resolve() and os.getuid() == 0
    start = time.time()
    p = Path((e / "directory").read_text().strip())
    assert p.parent == Path("/tmp") and re.fullmatch(r"p13a-dind-[a-zA-Z0-9]{8}", p.name)
    assert p.resolve() == p and p.stat().st_uid == 0 and not p.stat().st_mode & 0o077
    with (e / "job.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert (e / "prepare.exit").exists()
        if not (e / "stop").exists():
            pid = int((e / "engine.pid").read_text())
            assert b"native_gcd/engine.sh" in Path(f"/proc/{pid}/cmdline").read_bytes()
            env = dict(
                PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                LANG="C.UTF-8",
                DOCKER_HOST="unix://" + str(p / "run/docker.sock"),
                DOCKER_CONFIG=str(p / "config"),
                HOME=str(p / "home"),
            )
            output = subprocess.check_output(
                ["nsenter", "-m", "-t", str(pid), "--", str(p / "bin/docker"), "ps", "-aq"],
                env=env,
                timeout=15,
            )
            assert not output.strip()
            (e / "stop").touch(exist_ok=False)
        while not (e / "supervisor.exit").exists() and time.time() - start < 100:
            time.sleep(1)
        assert (e / "supervisor.exit").read_text().strip() == "0" and (e / "stopped").exists()
        root = Path("/sys/fs/cgroup")
        assert not (root / "p13a-notebook").exists() and not (root / "docker").exists()
        assert (root / "cgroup.subtree_control").read_text().strip() == ""
        orig = json.loads((e / "initial.json").read_text())["cgroups"]
        assert all(
            (root / k).read_text().strip() == orig[k] for k in ["cpu.max", "memory.max", "pids.max"]
        )
        assert not (p / "store").is_mount() and not (p / "run/docker.sock").exists()
        assert (p / "mirror/blobs").is_symlink() and shutil.rmtree.avoids_symlink_attacks
        shutil.rmtree(p)
        assert not p.exists()
        with (e / "released.json").open("x") as f:
            json.dump(
                dict(
                    engine_exit=0,
                    cgroups_restored=True,
                    no_containers=True,
                    own_temp_removed=True,
                    cleanup_s=time.time() - start,
                    engine_lifetime_s=float((e / "stopped").read_text())
                    - float((e / "start").read_text()),
                ),
                f,
            )
        print("RELEASED")


if __name__ == "__main__":
    release(Path(sys.argv[1]))
