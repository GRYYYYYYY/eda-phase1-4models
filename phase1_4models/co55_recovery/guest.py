"""Offline two-container restore test. No grading, new solver actions or external calls."""

import base64
import json
import subprocess as sp
from pathlib import Path

from checkpoint import CAPTURE, RESTORE, atomic, digest, encode, pack, unpack

from gcd_guard import check_command

meta = json.loads(Path("/B.json").read_bytes())
ident = meta["identity"]
progress, files = unpack(Path("/B.point").read_bytes(), ident, meta["point_sha256"])
assert progress == meta["progress"] and ident["run_id"] == "p1v2-gcd-CO55-r1-B"
probe = Path("/probe.tcl").read_bytes()
assert digest(probe) == progress["probe_sha256"]
image = ident["image"]
out = Path("/out")


def docker(*args, data=None, timeout=300):
    p = sp.run(
        ["docker", *args], input=data, stdout=sp.PIPE, stderr=sp.PIPE, timeout=timeout
    )
    if p.returncode:
        (out / "failure.log").write_bytes(p.stdout + p.stderr)
        raise RuntimeError("docker " + args[0] + " rc " + str(p.returncode))
    return p.stdout


def exe(*args, data=None):
    return docker("exec", "-i", "-u", "ic_atlas", "-w", "/app", cid, *args, data=data)


def python(code, data=None):
    return exe("/usr/bin/python3", "-I", "-c", code, data=data)


def bash(command, data=None):
    return exe(
        "/bin/bash",
        "-ec",
        "source /OpenROAD-flow-scripts/env.sh >/dev/null 2>&1; set -eo pipefail; "
        + command,
        data=data,
    )


def capture():
    return {
        k: base64.b64decode(v, validate=True)
        for k, v in json.loads(python(CAPTURE)).items()
    }


print("RECOVERY image")
assert docker("image", "inspect", "--format={{.Id}}", image).decode().strip() == image
containers = []
sha = None
db = None
for attempt in range(2):
    cid = (
        docker(
            "run",
            "-d",
            "--pull",
            "never",
            "--network",
            "none",
            "--user",
            "ic_atlas",
            "--cpus",
            "16",
            "--memory",
            "24576m",
            "--pids-limit",
            "4096",
            "--cap-drop=ALL",
            "--security-opt",
            "no-new-privileges",
            "--entrypoint",
            "/bin/sleep",
            image,
            "infinity",
        )
        .decode()
        .strip()
    )
    assert len(cid) == 64
    containers.append(cid)
    try:
        print("RECOVERY isolation", attempt)
        exe("/bin/bash", "-ec", check_command())
        exe(
            "/bin/bash",
            "-ec",
            'test "$(df -Pk / | tail -1 | tr -s " " | cut -d" " -f2)" = 31457280; test ! -e out/gcd_synth.v',
        )
        if attempt:
            _, files = unpack((out / "restart.point").read_bytes(), ident, sha)
        python(
            RESTORE, encode({k: base64.b64encode(v).decode() for k, v in files.items()})
        )
        assert all(digest(files[k]) == v for k, v in meta["members"].items())
        print("RECOVERY restored", attempt, len(files))
        if not attempt:
            sim = bash(
                "iverilog -g2012 -o /tmp/check.vvp tb/tb_gcd.v src/gcd.v; vvp /tmp/check.vvp"
            )
            (out / "simulation.log").write_bytes(sim)
            assert b"ALL TESTS PASSED" in sim and b"FAILED" not in sim
            print("RECOVERY simulation pass")
            # A diagnostic derivative, never edit the original files or write a final submission.
            tcl = (
                probe.split(b'puts "DIE [database die_area]"')[0]
                + b"write_db /app/out/recovery_probe.odb\nexit\n"
            )
            log = bash(
                "cat > /tmp/probe.tcl; openroad -no_init -exit /tmp/probe.tcl", tcl
            )
            (out / "openroad.log").write_bytes(log)
            snap = capture()
            assert all(snap[k] == v for k, v in files.items())
            db = snap["out/recovery_probe.odb"]
            assert db
            raw = pack(
                ident,
                dict(progress, diagnostic=True),
                {k: snap[k] for k in [*files, "out/recovery_probe.odb"]},
            )
            sha = digest(raw)
            atomic(out / "restart.point", raw)
            print("RECOVERY saved diagnostic", len(db))
        else:
            check = b'read_db /app/out/recovery_probe.odb\nset blk [ord::get_db_block]\nputs "RECOVERED [$blk getName] [llength [$blk getInsts]]"\nexit\n'
            log = bash(
                "cat > /tmp/load.tcl; openroad -no_init -exit /tmp/load.tcl", check
            )
            (out / "readback.log").write_bytes(log)
            (line,) = [s for s in log.splitlines() if s.startswith(b"RECOVERED gcd ")]
            count = int(line.split()[-1])
            assert (
                count > 0
                and containers[0] != cid
                and files["out/recovery_probe.odb"] == db
            )
            print("RECOVERY readback pass", count)
    finally:
        docker("rm", "-f", cid)
        print("RECOVERY removed", attempt)
atomic(
    out / "verified.json",
    encode(
        dict(
            identity=ident,
            checkpoint=meta["point_sha256"],
            restored_members=len(meta["members"]),
            new_container=True,
            network="none",
            posts=0,
            official=False,
            simulation=True,
            diagnostic_db_sha256=digest(db),
            restart_sha256=sha,
            instances=count,
        )
    ),
)
