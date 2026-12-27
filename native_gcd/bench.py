"""Three fixed-input runs with no solver assets or extra mounts."""

import json
import os
import subprocess as sp
import sys
import time
import uuid
from pathlib import Path

from controls import build, docker, emit, gcd_guard, load, say, sha, stage

HERE = Path(__file__).resolve().parent
CAPS = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID"]


def install(cid, mode, backup):
    files = {}
    flow = HERE / "flow" if (HERE / "flow").is_dir() else HERE
    design = (
        HERE.parent / "docker0_check/atlas_gcd_integration/design"
        if (HERE / "flow").is_dir()
        else HERE
    )
    for name in [
        "orfs.sh",
        "odb.tcl",
        "odb.py",
        "common.tcl",
        "place.tcl",
        "cts.tcl",
        "route.tcl",
        "sta.tcl",
        "stream.py",
        "continue.tcl",
    ]:
        files["flow/" + name] = (flow / name).read_text()
    files["flow/measure.py"] = (HERE / "measure.py").read_text()
    if mode == "flow":
        for k in ["src/gcd.v", "tb/tb.sv", "flow/synth.tcl"]:
            files[k] = (design / Path(k).name).read_text()
    else:
        metadata = load(backup / "manifest.json")
        assert sha(backup / "workspace.tar") == metadata["archive"]
        with (backup / "workspace.tar").open("rb") as src:
            sp.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    "-u",
                    "ic_atlas",
                    "-w",
                    "/",
                    cid,
                    "tar",
                    "--no-same-owner",
                    "-xf",
                    "-",
                ],
                stdin=src,
                check=True,
            )
        files["flow/members.json"] = json.dumps(metadata["files"])
    code = "import json,sys,pathlib; data=json.load(sys.stdin); [pathlib.Path(k).write_text(v) for k,v in data.items()]"
    sp.run(
        ["docker", "exec", "-i", "-u", "ic_atlas", "-w", "/app", cid, "python3", "-I", "-c", code],
        input=json.dumps(files).encode(),
        check=True,
    )


def probe(out, image, index, mode="flow", backup=None):
    caps = ["--cap-drop", "ALL"]
    for c in CAPS:
        caps += ["--cap-add", c]
    cid = docker(
        "run",
        "--pull",
        "never",
        "-d",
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
        *caps,
        "--entrypoint",
        "/bin/sleep",
        image,
        "infinity",
    )
    dest = out / (mode + str(index))
    try:
        meta = json.loads(docker("inspect", cid))[0]
        hc = meta["HostConfig"]
        assert not meta["Mounts"] and not hc["Privileged"] and hc["NetworkMode"] == "none"
        assert (hc["NanoCpus"], hc["Memory"], hc["PidsLimit"]) == (16 * 10**9, 24 * 2**30, 4096)
        say("CAPS", hc["CapDrop"], hc["CapAdd"])

        def normalize(xs):
            return {k.upper().removeprefix("CAP_") for k in xs}

        assert normalize(hc["CapDrop"]) == {"ALL"} and normalize(hc["CapAdd"]) == set(CAPS)
        assert hc["PidMode"] != "host" and hc["IpcMode"] == "private"
        assert docker("exec", "-u", "ic_atlas", cid, "id", "-u") == "2000"
        assert (
            docker("exec", cid, "cat", "/proc/sys/kernel/random/boot_id")
            == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        )
        docker("exec", "-u", "ic_atlas", cid, "/bin/bash", "-ec", gcd_guard.check_command())
        install(cid, mode, backup)
        say("BEGIN", index, mode, "solver")
        with (out / f"{mode}{index}.console").open("xb") as f:
            cmd = [
                "docker",
                "exec",
                "-u",
                "ic_atlas",
                "-w",
                "/app",
                cid,
                "python3",
                "-IBu",
                "flow/measure.py",
                mode,
                str(index),
            ]
            p = sp.Popen(cmd, stdout=f, stderr=sp.STDOUT)
            last = time.monotonic()
            names = set()
            while p.poll() is None:
                if time.monotonic() - last >= 25:
                    last = time.monotonic()
                    summary = docker(
                        "exec",
                        "-u",
                        "ic_atlas",
                        cid,
                        "bash",
                        "-c",
                        'cd /app/out/probe && for f in *.log; do if [ -f "$f" ]; then echo "$f $(wc -c < "$f")"; fi; done',
                    )
                    say("PROGRESS", index, mode, summary.replace("\n", ", "))
                pid = meta["State"]["Pid"]
                try:
                    ns = os.readlink("/proc/" + str(pid) + "/ns/pid")
                    for proc in Path("/proc").glob("[0-9]*"):
                        if os.readlink(proc / "ns/pid") != ns:
                            continue
                        name = (proc / "comm").read_text().strip()
                        if (
                            name in ("openroad", "yosys", "klayout", "vvp", "iverilog")
                            and name not in names
                        ):
                            names.add(name)
                            say(
                                "EXEC",
                                index,
                                name,
                                Path(os.readlink(proc / "exe")).name,
                                "ppid",
                                (proc / "stat").read_text().split()[3],
                            )
                except OSError:
                    pass
                try:
                    p.wait(timeout=0.5)
                except sp.TimeoutExpired:
                    pass
        sp.run(["docker", "cp", cid + ":/app/out/probe", str(dest)], check=True)
        for line in (dest / "events.jsonl").read_text().splitlines():
            emit(out, **json.loads(line))
        if p.returncode:
            say("BENCH_ERROR", (out / f"{mode}{index}.console").read_text()[-1250:])
            raise RuntimeError("flow error")
    finally:
        docker("rm", "-f", cid)


def main():
    assert __debug__
    src, out = map(lambda x: Path(x).resolve(), sys.argv[1:3])
    out.mkdir(parents=True, exist_ok=True)
    task = out / "work/gcd"
    stage(src, task)
    tag = "p13a-bench:" + uuid.uuid4().hex[:10]
    for index in range(1, 4):
        image = os.getenv("RESUME_IMAGE") if index == 1 else None
        if image:
            assert docker("image", "inspect", "--format", "{{.Id}}", image) == image
            say("REUSE", index, image)
        else:
            image = build(out, task, tag, index)
        probe(out, image, index)
        if len(sys.argv) > 3:
            probe(out, image, index, "recovery", Path(sys.argv[3]))
    say("BENCH_DONE")


if __name__ == "__main__":
    main()
