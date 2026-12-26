"""One offline Harbor environment, no model, reference agent, checkpoint or verifier."""
import asyncio
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

os.umask(0o077)
os.environ.update(PYTHONDONTWRITEBYTECODE="1", LITELLM_LOCAL_MODEL_COST_MAP="True",
                  LANG="C.UTF-8")
sys.dont_write_bytecode = True
sys.path[:0] = ["/inputs/atlas/adapters", "/inputs/packages"]
out = Path("/out")
task = Path("/inputs/atlas/tasks/spec2gds/digital/gcd")
cfg = json.loads(Path("/params.json").read_text())
base = task / "environment"
assert __debug__ and not Path("/inspire").exists()
assert {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in base.rglob("*") if p.is_file()} == cfg["context"]
spec = {Path(k).name: v for k, v in cfg["context"].items() if k.startswith("spec/")}
assert len(spec) == 3
print("BEGIN Harbor import", flush=True)
from harbor.models.task.task import Task
from harbor.models.trial.paths import TrialPaths
from ic_atlas_harbor.digital import GuardedDockerEnvironment
from importlib.metadata import version


def build_context():
    if cfg["variant"] == "runtime":
        return base
    assert cfg["variant"] == "build"
    dest = Path("/tmp/derived-gcd/gcd/environment")
    shutil.copytree(base, dest)
    recipe = dest / "Dockerfile"
    before = recipe.read_text()
    anchor = "COPY --chmod=0644 spec/ /app/spec/\n"
    assert before.count(anchor) == 1
    after = before.replace(anchor, anchor + "RUN chmod 0555 /app/spec\n")
    recipe.write_text(after)
    diff = difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                "a/environment/Dockerfile", "b/environment/Dockerfile")
    (out / "spec_fix.patch").write_text("".join(diff))
    assert (base / "Dockerfile").read_text() == before
    assert {str(p.relative_to(dest)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in dest.rglob("*") if p.is_file()} == {
                **cfg["context"], "Dockerfile": hashlib.sha256(after.encode()).hexdigest()}
    return dest


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


async def run():
    session = "gcd-probe-" + cfg["id"]
    paths = TrialPaths(Path("/tmp") / session)
    paths.mkdir()
    t = Task(task)
    context = build_context()
    env = GuardedDockerEnvironment(
        environment_dir=context, environment_name=t.short_name, session_id=session,
        task_config_path=task / "task.toml", official_tests=task / "tests",
        trial_paths=paths, task_env_config=t.config.environment,
    )
    result = dict(variant=cfg["variant"], harbor=version("harbor"), docker=docker("version", "--format",
                  "{{.Server.Version}}"), archived=cfg["image"], session=session)
    assert docker("image", "inspect", "--format", "{{.Id}}", cfg["image"]) == cfg["image"]
    report = out / "integration.json"

    def save():
        report.write_text(json.dumps(result, indent=2) + "\n")

    async def execute(key, command, user="ic_atlas"):
        print("BEGIN", key, flush=True)
        r = await env.exec(command, user=user, cwd="/app", timeout_sec=300)
        data = r.stdout or ""
        log = data + "\n" + (r.stderr or "")
        (out / (key + ".log")).write_text(log)
        if r.return_code:
            print("STEP_FAILED", key, r.return_code, log[-800:], flush=True)
            raise RuntimeError(key)
        print("CHECK", key, "rc=0", flush=True)
        return data

    async def probe(key):
        command = shlex.join(["/usr/bin/python3", "-I", "-c",
                              Path("/inside.py").read_text(),
                              json.dumps({"files": spec, "tools": True})])
        item = json.loads(await execute(key, command))
        result[key] = item
        save()
        assert item["uid"] == 2000 and item["owner"] == 0
        assert item["workdir_write"] and item["hidden_denied"] and item["spec_names"]
        assert not item["writable"] and item["official_selfcheck"]
        count = sum(v["read"] for v in item["files"].values())
        print("CHECK", key, item["mode"], count, "of 3", flush=True)
        return item

    try:
        print("BEGIN GuardedDockerEnvironment.start", result["harbor"], flush=True)
        await env.start(force_build=False)
        isolation = paths.trial_dir / "isolation.json"
        result["isolation"] = json.loads(isolation.read_text())
        result["image_matches_archive"] = result["isolation"]["actual_image_id"] == cfg["image"]
        save()
        before = await probe("before")
        if cfg["variant"] == "runtime":
            assert before["mode"] == "0o644"
            assert all(f.get("reason") == "EACCES" for f in before["files"].values())
            await execute("directory_only", "chmod 0555 /app/spec", user="root")
        else:
            assert before["mode"] == "0o555" and before["searchable"]
            assert all(f["read"] and f["sha_match"] and not f["writable"]
                       and f["mode"] == "0o644" for f in before["files"].values())
            assert not result["image_matches_archive"]
        await env.start_agent()
        after = await probe("after")
        assert after["mode"] == "0o555" and after["searchable"]
        assert all(f["read"] and f["sha_match"] and not f["writable"] and f["mode"] == "0o644"
                   for f in after["files"].values())
        # Seed only this disposable container. Use noclobber for the old files.
        files = cfg["design"]
        assert set(files) == {"gcd.v", "tb.sv", "synth.tcl", "floorplan.tcl",
                             "readback.tcl", "steps.sh"}
        writes = ["set -eC", "test $(id -u) = 2000",
                  "echo 'module gcd(); endmodule' > /app/src/previous.v",
                  "echo keep > /app/out/old-run.txt", "set +C"]
        for name, data in files.items():
            sub = {"gcd.v": "src", "tb.sv": "tb"}.get(name, "flow")
            writes.append("printf %s " + shlex.quote(data) + " > /app/" + sub + "/" + name)
        await execute("workspace", "\n".join(writes))
        for key in ("prepare", "rtl", "synth", "gates", "floorplan", "readback", "repeat"):
            log = await execute(key, "PLATFORM_DIR=/app/out/old-pdk bash /app/flow/steps.sh " + key)
            if key in ("rtl", "gates", "repeat"):
                m = re.search(r"PASS transactions=128 reset_aborts=2 max_latency=(\d+)", log)
                assert m and 0 < int(m[1]) <= 131072, key
                result[key] = m[0]
            if key == "floorplan":
                result["instances"] = int(re.search(r"FLOORPLAN top=gcd instances=(\d+)", log)[1])
            if key == "readback":
                m = re.search(r"READBACK top=gcd instances=(\d+) rows=(\d+) terminals=54", log)
                assert m and int(m[1]) == result["instances"] and int(m[2]) > 0
                result[key] = m[0]
            if key in result:
                print("CHECK", key, result[key], flush=True)
            save()
        assert result["rtl"] == result["gates"] == result["repeat"]
        await env.seal_agent(reason="finished")
        for name in ["agent_clock_start.json", "agent_clock_end.json", "isolation.json"]:
            shutil.copyfile(paths.trial_dir / name, out / name)
        result["sealed"] = json.loads((out / "agent_clock_end.json").read_text())["clock"]["state"]
        assert result["sealed"] == "complete"
        for name in ["gates.v", "floorplan.odb"]:
            await env.download_file("/app/out/probe/" + name, out / name)
            assert (out / name).stat().st_size > 0
        save()
    finally:
        print("BEGIN Harbor stop", flush=True)
        await env.stop(delete=False)
    assert not docker("ps", "-aq", "--filter", "label=com.docker.compose.project=" + session)
    result["stopped"] = True
    save()
    print("DIAG_DONE", flush=True)


asyncio.run(run())
