"""Local CPU notebook preflight. No provisioning, model traffic or changes to the gate."""

import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
os.umask(0o077)


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def check(*args):
    try:
        p = subprocess.run(args, timeout=12, capture_output=True)
    except subprocess.TimeoutExpired:
        return "timeout"
    except FileNotFoundError:
        return "missing"
    except OSError as e:
        return type(e).__name__
    if not p.returncode:
        return "ok"
    for msg in (
        b"Operation not permitted",
        b"Permission denied",
        b"Read-only file system",
    ):
        if msg in p.stderr:
            return msg.decode()
    return "exit_" + str(p.returncode)


def inspect_node():
    cg = Path("/sys/fs/cgroup")
    limits = {
        k: read(cg / k)
        for k in ("cpu.max", "memory.max", "pids.max", "cgroup.controllers")
    }
    caps = int(
        next(
            line.split()[1]
            for line in read("/proc/self/status").splitlines()
            if line.startswith("CapEff:")
        ),
        16,
    )
    report = {
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "hostname_sha256": hashlib.sha256(platform.node().encode()).hexdigest(),
        "kernel": platform.release(),
        "uid": os.geteuid(),
        "affinity_count": len(os.sched_getaffinity(0)),
        "limits": limits,
        "cgroup_writable": os.access(cg, os.W_OK),
        "sys_admin": bool(caps & (1 << 21)),
        "net_admin": bool(caps & (1 << 12)),
        "kvm": os.access("/dev/kvm", os.R_OK | os.W_OK),
        "docker_socket": Path("/var/run/docker.sock").is_socket(),
        "tools": {
            t: bool(shutil.which(t))
            for t in "docker dockerd containerd bwrap unshare nft ip nsenter".split()
        },
        "netns_count": len(list(Path("/run/netns").glob("*"))),
        "user_namespace": check("unshare", "-Ur", "true"),
        "private_proc_unshare": check("unshare", "-Urmpf", "--mount-proc", "true"),
        "private_net_unshare": check("unshare", "-Urn", "true"),
        "local_free_gib": shutil.disk_usage("/tmp").free // 2**30,
        "shared_python": check(
            str(ROOT / ".venv/bin/python"),
            "-B",
            "-c",
            "import sys;assert sys.version_info[:2]==(3,12)",
        ),
        "gcd_visible": (
            ROOT / "atlas/tasks/spec2gds/digital/gcd/instruction.md"
        ).is_file(),
        "schedule_sha256": hashlib.sha256(
            (ROOT.parent / "EDA_Phase1_4Models/phase1_96.csv").read_bytes()
        ).hexdigest(),
        "target": "BLOCKED_BRIDGE",
    }
    try:
        import platform_check as gate

        report["private_proc_bwrap"] = gate.private_proc()
    except Exception as e:
        report["private_proc_bwrap"] = type(e).__name__
    try:
        import platform_check as gate

        report["target"] = gate.platform_id()
        report["gcd_calibrated"] = gate.calibration_ok()
    except Exception as e:
        report["platform_error"] = type(e).__name__
    return report


if __name__ == "__main__":
    result = inspect_node()
    path = ROOT / "evidence/p11/notebook"
    path.mkdir(parents=True, exist_ok=True)
    out = path / (uuid.uuid4().hex + ".json")
    data = json.dumps(result, indent=2)
    with out.open("x") as f:
        f.write(data + "\n")
    print(data)
    print("saved", out.name)
