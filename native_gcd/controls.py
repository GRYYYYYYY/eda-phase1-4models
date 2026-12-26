"""Native or TCG controls on a dedicated, local Docker Engine. No model clients."""

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess as sp
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not (HERE / "gcd_guard.py").is_file():
    sys.path.insert(0, str(HERE.parent / "phase1_4models"))
import gcd_guard


def load(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def say(*msg):
    print(stamp(), *msg, flush=True)


def emit(out, **r):
    with (out / "timing.jsonl").open("a") as f:
        print(json.dumps(r), file=f)
    say("MEASURE", json.dumps(r))


def docker(*args):
    return sp.check_output(["docker", *args], text=True).strip()


def get_stats(root):
    def text(key, default=""):
        try:
            return (root / key).read_text()
        except OSError:
            return default

    cpu = dict(line.split() for line in text("cpu.stat").splitlines())
    stats = {
        "cpu_s": int(cpu.get("usage_usec", 0)) / 1e6,
        "memory_B": int(text("memory.current", "0")),
    }
    io = text("io.stat")
    for k in ["rbytes", "wbytes"]:
        stats[k] = sum(map(int, re.findall(r"\b" + k + r"=(\d+)", io))) if io.strip() else None
    return stats


def delta(samples):
    if len(samples) < 2:
        return {}
    v = [s[1] for s in samples]
    return dict(
        cpu_s=round(v[-1]["cpu_s"] - v[0]["cpu_s"], 6),
        peak_memory_B=max(i["memory_B"] for i in v),
        **{
            k: v[-1][k] - v[0][k] if v[-1][k] is not None and v[0][k] is not None else None
            for k in ("rbytes", "wbytes")
        },
        sample_count=len(v),
        span_s=round(samples[-1][0] - samples[0][0], 3),
    )


def cgroup(cid):
    pid = int(docker("inspect", "--format", "{{.State.Pid}}", cid))
    loc = Path(f"/proc/{pid}/cgroup").read_text().split("0::")[-1].strip()
    path = Path("/sys/fs/cgroup") / loc.lstrip("/")
    assert cid in path.name and (path / "cpu.stat").is_file()
    return path


def control(out, task, index, kind):
    name = f"gcd-{kind}-{uuid.uuid4().hex[:12]}"
    trial = out / name
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "ic_atlas_harbor.digital.runner",
        "--task",
        str(task),
        "--trials-dir",
        str(out),
        "--trial-name",
        name,
        "--check",
        kind,
    ]
    say("BEGIN", index, kind)
    samples = []
    observed = set()

    def trace(row):
        say("OFFICIAL_EXEC", index, kind, row)
        with (out / "processes.jsonl").open("a") as f:
            print(json.dumps(dict(run=index, kind=kind, **row)), file=f)

    cg = None
    started = time.monotonic()
    last = started
    with (out / (name + ".log")).open("xb") as log, (out / (name + ".samples")).open("x") as series:
        p = sp.Popen(cmd, cwd=task.parent, stdout=log, stderr=sp.STDOUT)
        while p.poll() is None:
            if cg is None and (trial / "isolation.json").exists():
                try:
                    iso = load(trial / "isolation.json")
                    cg = cgroup(iso["container_id"])
                    disk = os.statvfs(
                        "/proc/"
                        + docker("inspect", "--format", "{{.State.Pid}}", iso["container_id"])
                        + "/root"
                    )
                    layer = disk.f_blocks * disk.f_frsize
                    say("ACTIVE", index, kind, layer)
                except (sp.CalledProcessError, OSError, ValueError, AssertionError):
                    cg = None
            if cg and cg.is_dir():
                now = time.time()
                data = get_stats(cg)
                if os.environ.get("P13A_NATIVE") == "1":
                    import observe

                    observe.sample(cg, observed, trace)
                if data["cpu_s"] and data["memory_B"]:
                    samples.append((now, data))
                    print(json.dumps(samples[-1]), file=series, flush=True)
            if time.monotonic() - last >= 45:
                last = time.monotonic()
                phase = (
                    "verify"
                    if (trial / "agent_clock_end.json").exists()
                    else "agent"
                    if (trial / "agent_clock_start.json").exists()
                    else "setup"
                )
                say(
                    "PROGRESS",
                    index,
                    kind,
                    phase,
                    round(last - started),
                    samples[-1][1] if samples else {},
                )
            time.sleep(0.1 if os.environ.get("P13A_NATIVE") == "1" else 0.5)
    elapsed = time.monotonic() - started
    if p.returncode or not (trial / "verifier/rubric_result.json").is_file():
        say("CONTROL_ERROR", kind, p.returncode, (out / (name + ".log")).read_text()[-650:])
        raise RuntimeError("official control")
    result = load(trial / "result.json")
    grade = load(trial / "verifier/rubric_result.json")
    seal = load(trial / "agent_clock_end.json")["clock"]
    assert seal["state"] == "complete" and seal["reason"] == "finished"
    assert result["exception_info"] is None
    iso = load(trial / "isolation.json")
    if os.environ.get("P13A_NATIVE") == "1":
        import identity

        assert iso["context_sha256"] == identity.EXPECTED
        if kind == "oracle":
            assert "openroad" in observed and "klayout" in observed
    assert (
        iso["network_mode"] == "none"
        and iso["allocated_cpus"] == 16
        and iso["memory_bytes"] == 24 * 2**30
        and iso["pids_limit"] == 4096
    )
    assert cg is not None and layer == 30 * 2**30, "unverified writable-layer quota"
    oracle = kind == "oracle"
    assert grade["final_quality_available"] and grade["otq_available"]
    assert (
        grade["final_qualified"] == oracle
        and abs(grade["final_quality_score"] - int(oracle)) < 0.001
    )
    assert grade["verified_history_count"] == grade["admitted_history_count"] == int(oracle)
    assert abs(float((trial / "verifier/reward.txt").read_text()) - int(oracle)) < 0.001
    odb = None
    if oracle:
        odb = load(trial / "verifier/final_checks.json")["input_odb_sha256"]
        assert odb == "b3a8f5d066c4f2b1d08978a6a35850bb204ed893160dbd4626067afbfa312cac"
        assert sha(trial / "agent/checkpoint_inputs/iter_000/out/6_final.odb") == odb
    for stage in ("environment_setup", "agent_execution", "verifier"):
        t0, t1 = [
            dt.datetime.fromisoformat(result[stage][k].replace("Z", "+00:00")).timestamp()
            for k in ("started_at", "finished_at")
        ]
        ss = [s for s in samples if t0 <= s[0] <= t1]
        emit(out, run=index, kind=kind, stage=stage, wall_s=round(t1 - t0, 6), **delta(ss))
    emit(
        out,
        run=index,
        kind=kind,
        stage="trial",
        wall_s=round(elapsed, 6),
        quality=grade["final_quality_score"],
        qualified=grade["final_qualified"],
        otq=grade["otq_score"],
        task_passed=grade["task_passed"],
        checkpoints=grade["verified_history_count"],
        odb=odb,
        layer_B=layer,
        image=iso["actual_image_id"],
        agent_cpu_s=(seal["end"]["cpu_ns"] - seal["start"]["cpu_ns"]) / 1e9,
        **delta(samples),
    )


def stage(src, task):
    task.mkdir(parents=True)
    for name in ("instruction.md", "task.toml"):
        shutil.copyfile(src / name, task / name)
    for name in ("tests", "solution"):
        shutil.copytree(src / name, task / name)
    assert (task / "solution/solve.sh").stat().st_mode & 0o111
    cfg = load(
        HERE / "inputs.json"
        if (HERE / "inputs.json").exists()
        else HERE.parent / "docker0_check/inputs.json"
    )
    ctx = src / "environment"
    assert {str(f.relative_to(ctx)): sha(f) for f in ctx.rglob("*") if f.is_file()} == cfg[
        "context"
    ]
    say("STAGE", gcd_guard.stage_environment(ctx, task / "environment"))
    for side in ["tests", "solution"]:
        assert all(
            not f.is_symlink() and sha(f) == sha(task / f.relative_to(src))
            for f in (src / side).rglob("*")
            if f.is_file()
        )


def build(out, task, tag, index):
    cmd = ["docker", "build", "--pull=false", "--network=none", "--progress=plain", "-t", tag]
    if index == 1:
        cmd.append("--no-cache")
    cmd.append(str(task / "environment"))
    log = out / f"build-{index}.log"
    say("BEGIN", index, "build")
    from build_meter import Meter

    meter = Meter()
    start = last = time.monotonic()
    with log.open("xb") as f:
        p = sp.Popen(cmd, stdout=f, stderr=sp.STDOUT)
        while p.poll() is None:
            try:
                p.wait(timeout=0.5)
            except sp.TimeoutExpired:
                meter.sample()
                if time.monotonic() - last < 30:
                    continue
                last = time.monotonic()
                say(
                    "BUILD",
                    index,
                    log.stat().st_size,
                    log.read_text(errors="replace").splitlines()[-1][:95]
                    if log.stat().st_size
                    else "waiting",
                )
    wall = time.monotonic() - start
    meter.sample()
    if p.returncode:
        say("BUILD_ERROR", log.read_text()[-800:])
        raise RuntimeError("build")
    image = docker("image", "inspect", "--format", "{{.Id}}", tag)
    lines = log.read_text()
    cached = len(re.findall(r"^#\d+ CACHED", lines, re.M))
    emit(
        out,
        run=index,
        kind="docker",
        stage="build",
        wall_s=round(wall, 6),
        cache_hits=cached,
        image=image,
        **meter.result(),
    )
    preflight(image, index)
    return image


def preflight(image, index):
    if os.environ.get("P13A_NATIVE") == "1":
        from split import split

        split()
    caps = ["--cap-drop", "ALL"]
    for c in ["CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID"]:
        caps += ["--cap-add", c]
    cmd = (
        "set -e; "
        + gcd_guard.check_command()
        + """
test "$(stat -c %a /app/spec)" = 555
test "$(cat /sys/fs/cgroup/cpu.max)" = '1600000 100000'
test "$(cat /sys/fs/cgroup/memory.max)" = 25769803776
test "$(cat /sys/fs/cgroup/pids.max)" = 4096
test "$(stat -f -c '%b %S' / | awk '{printf \"%.0f\", $1*$2}')" = 32212254720
python3 -I /etc/ic_atlas/check_agent_environment.py"""
    )
    check = docker(
        "run",
        "--rm",
        "--pull",
        "never",
        "--network",
        "none",
        "--cpus",
        "16",
        "--memory",
        "24576m",
        "--pids-limit",
        "4096",
        "--user",
        "ic_atlas",
        *caps,
        "--entrypoint",
        "/bin/bash",
        image,
        "-ec",
        cmd,
    )
    say("PREFLIGHT_OK", index, check[-80:])
    return image


def main():
    assert __debug__
    src, out = map(lambda x: Path(x).resolve(), sys.argv[1:3])
    out.mkdir(parents=True, exist_ok=True)
    task = out / "work/gcd"
    stage(src, task)
    tag = "p13a-gcd:" + uuid.uuid4().hex[:10]
    for i in range(1, 4):
        resume = i == 1 and os.environ.get("RESUME_IMAGE")
        if resume:
            assert docker("image", "inspect", "--format", "{{.Id}}", resume) == resume
        else:
            build(out, task, tag, i)
        for kind in ("noop", "oracle"):
            if resume and kind == "noop":
                continue
            control(out, task, i, kind)
    say("CONTROLS_DONE")


if __name__ == "__main__":
    main()
