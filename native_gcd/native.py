"""Run a resumable native-only series on a dedicated, quota-limited Docker Engine."""

import fcntl
import hashlib
import importlib.metadata
import json
import os
import subprocess as sp
import sys
import time
from pathlib import Path

import bench
from controls import build, control, docker, load, preflight, say, stage

ATLAS = "f3bbecdc3f7805ac51711cc6afc59c52d3067754"
BASE = "openroad/orfs@sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045"
GCD = "tasks/spec2gds/digital/gcd"


def verify_engine():
    p = Path(os.environ["DOCKER_CONFIG"]).absolute().parent
    assert p.name.startswith("p13a-dind-") and p.parent == Path("/tmp")
    assert os.environ["DOCKER_HOST"] == "unix://" + str(p / "run/docker.sock")
    pid = int((p / "run/dockerd.pid").read_text())
    assert Path(os.readlink(f"/proc/{pid}/exe")) == p / "bin/dockerd"
    assert os.readlink(f"/proc/{pid}/ns/mnt") == os.readlink("/proc/self/ns/mnt")
    assert (
        docker("info", "--format", "{{.Driver}} {{.CgroupVersion}} {{.ContainersRunning}}")
        == "overlay2 2 0"
    )
    assert docker("image", "inspect", "--format", "{{.Architecture}}", BASE) == "amd64"
    assert (
        docker("version", "--format", "{{.Server.Arch}}") == "amd64"
        and os.uname().machine == "x86_64"
    )
    assert importlib.metadata.version("harbor") == "0.21.0"
    say(
        "ENGINE",
        docker("version", "--format", "{{.Server.Version}}"),
        docker("compose", "version"),
        docker("buildx", "version"),
        "harbor",
        importlib.metadata.version("harbor"),
    )
    return p


def fetch_inputs(src, dest):
    if not dest.exists():
        tmp = dest.with_name("source-" + str(time.time_ns()))
        tmp.mkdir(mode=0o700)
        rows = sp.check_output(
            [
                "git",
                "-c",
                "protocol.allow=never",
                "-C",
                str(src),
                "ls-tree",
                "-rz",
                ATLAS,
                "--",
                GCD,
                "adapters/ic_atlas_harbor",
            ],
            env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0"),
        )
        for row in rows.rstrip(b"\x00").split(b"\x00"):
            info, name = row.decode().split("\t", 1)
            mode, kind, oid = info.split()
            assert mode in ["100644", "100755"] and kind == "blob"
            path = src / name
            assert not path.is_symlink() and path.resolve().is_relative_to(src)
            data = path.read_bytes()
            assert hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == oid, name
            target = tmp / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
            # The TCG cache was staged under umask 077. Its reference alone
            # uses tracked readable Git modes, as required by Harbor.
            perms = int(mode[-3:], 8)
            target.chmod(perms if name.startswith(GCD + "/solution/") else perms & 0o700)
        for subdir in (tmp / GCD / "solution").rglob("*"):
            if subdir.is_dir():
                subdir.chmod(0o755)
        (tmp / GCD / "solution").chmod(0o755)
        tmp.rename(dest)
    os.environ["PYTHONPATH"] = str(dest / "adapters")
    os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP="True", PYTHONDONTWRITEBYTECODE="1")
    assert not os.environ.get("OPENAI_API_KEY")
    return dest / GCD


def main():
    assert __debug__
    os.umask(0o077)
    out, atlas, backup = [Path(x).resolve() for x in sys.argv[1:4]]
    out.mkdir(mode=0o700, exist_ok=True)
    lock = (out / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    verify_engine()
    os.environ["P13A_NATIVE"] = "1"
    ready = out / "done.json"
    done = load(ready) if ready.exists() else {}

    def run(key, call, *args):
        if key in done:
            return done[key]
        value = call(*args)
        tmp = out / "done.new"
        done[key] = value or True
        tmp.write_text(json.dumps(done, indent=2))
        tmp.replace(ready)
        return done[key]

    src = fetch_inputs(atlas, out / "atlas")
    task = out / "work/gcd"
    run("stage", stage, src, task)
    for f in ("instruction.md", "task.toml"):
        (task / f).chmod(0o644)
    import identity

    identity.check(task)
    for i in range(1, 4):
        if f"build{i}" not in done and (out / "timing.jsonl").exists():
            for line in (out / "timing.jsonl").read_text().splitlines():
                row = json.loads(line)
                if row["run"] == i and row["stage"] == "build":
                    run(f"build{i}", preflight, row["image"], i)
        image = run(f"build{i}", build, out, task, "p13a-native:gcd", i)
        assert docker("image", "inspect", "--format", "{{.Id}}", image) == image
        for m in ["flow", "recovery"]:
            run(f"{m}{i}", bench.probe, out, image, i, m, backup)
        for kind in ("noop", "oracle"):
            run(f"{kind}{i}", control, out, task, i, kind)
    from provenance import record_layers

    record_layers(out, docker)
    say("NATIVE_DONE")


if __name__ == "__main__":
    main()
