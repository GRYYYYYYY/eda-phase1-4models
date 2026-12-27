"""Common host-only checks and fresh isolated probe container."""

import contextlib
import hashlib
import json
import os
import subprocess as sp
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "native_gcd"))
import identity as identity
import native

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controls import docker, gcd_guard, load

from native_gcd import provenance


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ready(state):
    assert __debug__ and os.getenv("P13A_NATIVE") == "1"
    assert not any(
        name in os.environ
        for name in ["SSY_AUTH_FILE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"]
    )
    work = native.verify_engine()
    engine = hashlib.sha256(
        (str(work) + docker("info", "--format", "{{.ID}}")).encode()
    ).hexdigest()
    record = load(state / "build2.json")
    assert record["engine"] == engine
    img = (state / "built").read_text().strip()
    assert (
        record["id"] == img and record["rootfs"] == provenance.digest_layers(img, docker)["rootfs"]
    )
    assert not docker("ps", "-aq")
    from split import split

    split()
    return img


def isolation(meta):
    hc = meta["HostConfig"]
    assert not meta["Mounts"] and not hc["Privileged"] and not hc["Binds"] and not hc["Devices"]
    assert hc["NetworkMode"] == "none" and hc["IpcMode"] == "private" and hc["PidMode"] != "host"
    assert (hc["NanoCpus"], hc["Memory"], hc["PidsLimit"]) == (16000000000, 24 * 2**30, 4096)
    assert {c.removeprefix("CAP_") for c in hc["CapAdd"]} == set(controls_caps)
    assert hc["CapDrop"] == ["ALL"]
    pid = meta["State"]["Pid"]
    disk = os.statvfs("/proc/" + str(pid) + "/root")
    assert disk.f_frsize * disk.f_blocks == 30 * 2**30
    return dict(
        network="none",
        ipc="private",
        privileged=False,
        has_host_binds=False,
        cpus=16,
        memory_B=24 * 2**30,
        pids=4096,
        write_pool_B=30 * 2**30,
    )


controls_caps = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID"]


@contextlib.contextmanager
def fresh(img):
    args = ["--cap-drop", "ALL"]
    for name in controls_caps:
        args += ["--cap-add", name]
    cid = docker(
        "run",
        "-d",
        "--pull=never",
        "--network=none",
        "--ipc=private",
        "--cpus=16",
        "--memory=24576m",
        "--pids-limit=4096",
        "--user=ic_atlas",
        *args,
        "--entrypoint",
        "/bin/sleep",
        img,
        "infinity",
    )

    def run(*cmd, data=None, cwd="/app"):
        return sp.check_output(
            ["docker", "exec", "-i", "-w", cwd, "-u", "ic_atlas", cid, *cmd],
            input=data,
            timeout=120,
        )

    try:
        m = json.loads(docker("inspect", cid))[0]
        assert m["Image"] == img
        evidence = isolation(m)
        run("bash", "-ec", gcd_guard.check_command() + '\ntest "$(stat -c %a /app/spec)" = 555')
        yield cid, run, evidence
    finally:
        docker("rm", "-f", cid)


def setup_bundle(state):
    root = state.parent / "bundle"
    path = root / "phase1_4models"
    pin = load(root / "bundle.json")
    assert (
        pin["mock_only"] and pin["upstream"] is None and sha(root / "bin/claude") == pin["client"]
    )
    assert all(sha(path / k) == h for k, h in pin["files"].items())
    sys.path.insert(0, str(path))
    os.environ.update(
        PATH=str(root / "bin") + ":" + os.environ["PATH"],
        CLAUDE_BIN=str(root / "bin/claude"),
        PYTHONPATH=str(path) + ":" + str(path / "atlas/adapters"),
        LITELLM_LOCAL_MODEL_COST_MAP="True",
    )
    return path
