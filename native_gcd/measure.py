"""Run inside each isolated solver container as UID 2000."""

import hashlib
import json
import os
import re
import subprocess as sp
import sys
import time
from pathlib import Path

assert os.getuid() == 2000 and __debug__
import socket

assert [name for _, name in socket.if_nameindex()] == ["lo"]
assert not any(
    os.access(k, os.R_OK)
    for k in ["/var/run/docker.sock", "/tests", "/solution", "/auth", "/inputs"]
)
out = Path("/app/out/probe")
out.mkdir(exist_ok=True)
mode = sys.argv[1]
run = int(sys.argv[2])
root = Path("/sys/fs/cgroup")


def fileread(n):
    try:
        return (root / n).read_text()
    except OSError:
        return ""


def io():
    records = [s for row in fileread("io.stat").splitlines() for s in row.split()[1:]]
    return {
        k: sum(int(s.split("=")[1]) for s in records if s.startswith(k + "=")) if records else None
        for k in ["rbytes", "wbytes"]
    }


def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def record(**kw):
    row = json.dumps(dict(run=run, kind=mode, **kw))
    with (out / "events.jsonl").open("a") as f:
        print(row, file=f)
    print("EVENT", row, flush=True)


def cumulative_io():
    try:
        data = Path("/proc/self/io").read_text()
    except OSError:
        return {}
    return {
        k.rstrip(":"): int(v)
        for k, v in (line.split() for line in data.splitlines())
        if k in ["rchar:", "wchar:", "read_bytes:", "write_bytes:"]
    }


def measure(key, args, expect="", optional=False):
    log = out / (key + ".log")
    print("STEP", run, key, flush=True)
    initial = cumulative_io()
    t = time.monotonic()
    old = io()
    with log.open("wb") as f:
        p = sp.Popen(args, stdout=f, stderr=sp.STDOUT)
        # Snapshot logical I/O after exit but before reaping, when procfs supports it.
        logical = {}
        if hasattr(os, "waitid"):
            os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)
            try:
                pid_io = Path(f"/proc/{p.pid}/io").read_text()
            except OSError:
                pass
            else:
                logical = {
                    k.rstrip(":"): int(v)
                    for k, v in (x.split() for x in pid_io.splitlines())
                    if k in ["rchar:", "wchar:", "read_bytes:", "write_bytes:"]
                }
        pid, status, usage = os.wait4(p.pid, 0)
        p.returncode = os.waitstatus_to_exitcode(status)
    wall = time.monotonic() - t
    new = io()
    data = log.read_text(errors="replace")
    ok = not p.returncode and (not expect or expect in data)
    row = dict(
        stage=key,
        wall_s=round(wall, 6),
        cpu_s=round(usage.ru_utime + usage.ru_stime, 6),
        peak_memory_B=usage.ru_maxrss * 1024,
        exit=p.returncode,
        ok=ok,
        method="wait4",
        in_blocks=usage.ru_inblock,
        out_blocks=usage.ru_oublock,
        **{k: new[k] - old[k] if new[k] is not None and old[k] is not None else None for k in new},
    )
    if logical:
        row["io_source"] = "proc_child"
    elif initial:
        # On kernels that deny opening a zombie's /proc/PID/io, waiting
        # accounts the child to the supervisor. Includes its own counter reads.
        completed = cumulative_io()
        logical = {k: completed[k] - v for k, v in initial.items() if k in completed}
        row["io_source"] = "proc_parent_delta"
    row.update(logical)
    if key == "route":
        counts = re.findall(r"Number of violations = (\d+)", data)
        row["violations"] = int(counts[-1]) if counts else None
    if key in (
        "rtl",
        "python_odb",
        "tcl_odb",
        "sta",
        "gds",
        "read_b",
        "continue_b",
        "odb_builtin_b",
        "reload_b",
        "read_routed_b",
    ):
        row["observations"] = [
            s[:150]
            for s in data.splitlines()
            if s.startswith(
                (
                    "PASS transactions",
                    "TCL_ODB_OK",
                    "PY_ODB_OK",
                    "worst slack",
                    "GDS_OK",
                    "ModuleNotFoundError",
                )
            )
        ]
    if key == "plain_odb":
        row["import_error"] = "No module named 'odb'" in data
    record(**row)
    if not ok:
        print("OPTIONAL" if optional else "FAILED", key, data[-700:], flush=True)
        if not optional:
            raise RuntimeError(key)
    return ok


def launch(*args):
    return ["bash", "flow/orfs.sh", *args]


def flow():
    measure(
        "rtl",
        launch(
            "bash",
            "-ec",
            "iverilog -g2012 -s tb -o out/probe/rtl.vvp src/gcd.v tb/tb.sv && vvp out/probe/rtl.vvp",
        ),
        "PASS transactions=128",
    )
    measure("synth", launch("yosys", "-c", "flow/synth.tcl"))
    for step in ("place", "cts", "route"):
        measure(step, launch("tcl", "flow/" + step + ".tcl"))
    measure("sta", launch("tcl", "flow/sta.tcl"), "worst slack")
    measure("gds", launch("klayout", "-b", "-r", "flow/stream.py"), "GDS_OK")
    assert all(
        (out / k).stat().st_size
        for k in ("gates.v", "place.odb", "cts.odb", "route.odb", "route.def", "route.gds")
    )
    measure(
        "checkpoint_save",
        [
            "tar",
            "-cf",
            "out/probe/save.tar",
            "src/gcd.v",
            "constraint.sdc",
            "out/probe/route.odb",
            "out/probe/gates.v",
        ],
    )
    dest = out / "recovery"
    dest.mkdir()
    measure("checkpoint_restore", ["tar", "-xf", "out/probe/save.tar", "-C", str(dest)])
    for path in ["src/gcd.v", "constraint.sdc", "out/probe/route.odb", "out/probe/gates.v"]:
        assert digest(Path(path)) == digest(dest / path)
    os.environ["PROBE_ODB"] = str(dest / "out/probe/route.odb")
    measure("tcl_odb", launch("tcl", "flow/odb.tcl"), "TCL_ODB_OK")
    measure("plain_odb", ["python3", "-c", "import odb"], optional=True)
    measure("python_odb", launch("python", "flow/odb.py"), "PY_ODB_OK", optional=True)
    record(
        stage="checksums", files={k: digest(out / k) for k in ["route.odb", "gates.v", "route.gds"]}
    )


def recovery():
    hashes = json.loads(Path("/app/flow/members.json").read_text())
    assert len(hashes) == 75 and all(digest(Path("/") / k) == v for k, v in hashes.items())
    tar = Path("/app/out/b-test.tar")
    dest = Path("/app/out/b-restored")
    dest.mkdir()
    measure(
        "b_save",
        [
            "tar",
            "--format=ustar",
            "--mtime=@0",
            "--numeric-owner",
            "--owner=2000",
            "--group=2000",
            "--mode=0600",
            "--no-recursion",
            "-cf",
            str(tar),
            "-C",
            "/",
            "--",
            *sorted(hashes),
        ],
    )
    measure("b_restore", ["tar", "--no-same-owner", "-xf", str(tar), "-C", str(dest)])
    assert all(digest(dest / k) == v for k, v in hashes.items())
    record(stage="b_archive", members=len(hashes), archive=digest(tar), bytes=tar.stat().st_size)
    os.environ["PROBE_ODB"] = str(dest / "app/out/3_grt.odb")
    measure("read_b", launch("tcl", "flow/odb.tcl"), "TCL_ODB_OK")
    measure("plain_odb", ["python3", "-c", "import odb"], optional=True)
    measure("odb_builtin_b", launch("python", "flow/odb.py"), "PY_ODB_OK", optional=True)
    measure("continue_b", launch("tcl", "flow/continue.tcl"), "CONTINUE_OK")
    os.environ["PROBE_ODB"] = str(out / "continued.odb")
    measure("reload_b", launch("tcl", "flow/odb.tcl"), "TCL_ODB_OK")
    os.environ["PROBE_ODB"] = "/tmp/testout/4_route.odb"
    measure("read_routed_b", launch("tcl", "flow/odb.tcl"), "TCL_ODB_OK")
    assert all(digest(Path("/") / k) == v for k, v in hashes.items())
    record(stage="verified", members=len(hashes), continued=digest(out / "continued.odb"))


assert mode in ("flow", "recovery")
if mode == "flow":
    flow()
else:
    recovery()
