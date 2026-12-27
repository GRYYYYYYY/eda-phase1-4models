"""Launch the actual Harbor NativeAgent with the packed MCP bridge and a loopback fixture."""

import json
import os
import secrets
import shutil
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

from runtime import (
    docker,
    fresh,
    identity,
    isolation,
    load,
    provenance,
    ready,
    setup_bundle,
    sha,
)


def main(state, case):
    assert case in ["normal", "truncated"]
    begin = time.time()
    img = ready(state)
    root = setup_bundle(state)
    import core
    import manage
    import platform_check as pc
    from work_boundary import runner
    from work_checkpoint import CAPTURE, RESTORE, atomic, encode, unpack

    candidate = root / "atlas/tasks/spec2gds/digital/gcd"
    source = state / "series/work/gcd"
    identity.check(source)
    if not candidate.exists():
        shutil.copytree(state / "series/atlas/adapters", root / "atlas/adapters")
        shutil.copytree(source, candidate, ignore=shutil.ignore_patterns("solution"))
    assert not (candidate / "solution").exists()
    assert identity.manifest(candidate) == {
        k: v for k, v in identity.manifest(source).items() if k.split("/")[0] != "solution"
    }
    slot = core.SLOTS[1]
    assert (
        slot["run_id"] == "p1v2-gcd-CO55-r1-B"
        and core.plan.sha(core.prompt(slot)) == slot["user_prompt_sha256"]
    )
    name = slot["run_id"] + "-" + secrets.token_hex(6)
    out = manage.BASE / name
    out.mkdir(mode=0o700, parents=True)
    mark = state / (case + ".attempt")
    with mark.open("x") as f:
        f.write(name)
    count = 0
    print("FIXTURE", case, "prepared", time.time() - begin, flush=True)
    fake = out / "dummy"
    fake.write_text("fixture-no-credential")
    os.environ["LOCAL_DUMMY_FILE"] = str(fake)
    trial = out / "trial"
    timing = dict(start=begin)

    class Wire:
        def exchange(self, event):
            nonlocal count
            assert (
                count == 0
                and event["op"] == "boundary"
                and event["attempt"] == name
                and event["tool"] == 1
                and event["point"]
            )
            rec = out / "recovery"
            note = load(rec / "latest.json")
            assert note["point"] == event["point"] and note["identity"]["attempt"] == name
            raw = (rec / (note["point"] + ".point")).read_bytes()
            progress, files = unpack(raw, note["identity"], note["point"])
            assert progress == note["progress"] and progress["tools_sha256"] == sha(
                out / "private-tools.jsonl"
            )
            assert progress["outcome"] == event["outcome"]
            assert event["outcome"]["exit"] == (0 if case == "normal" else 23)
            assert files["out/drill.txt" if case == "normal" else "out/negative.txt"] == (
                b"phase-ok" if case == "normal" else b"error-probe"
            )
            iso = load(trial / "isolation.json")
            assert (
                iso["context_sha256"] == identity.EXPECTED
                and iso["actual_image_id"] == note["identity"]["image"]
            )
            rootfs = provenance.digest_layers(iso["actual_image_id"], docker)["rootfs"]
            assert rootfs == load(state / "build1.json")["rootfs"]
            checked = isolation(json.loads(docker("inspect", iso["container_id"]))[0])
            timing["ack"] = time.time()
            atomic(
                out / "boundary.json",
                encode(dict(point=note["point"], time=timing["ack"], rootfs=rootfs, **checked)),
            )
            print("CHECKPOINT", case, note["point"][:16], flush=True)
            count += 1
            return {"wait": False}

    with (out / "listener.log").open("xb") as log:
        gateway = sp.Popen(
            [
                "unshare",
                "-n",
                "--",
                sys.executable,
                "-Bu",
                str(root / "fixture_gateway.py"),
                str(out),
                case,
            ],
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            cwd=root,
            stdout=log,
            stderr=sp.STDOUT,
        )
    try:
        for _ in range(160):
            if (out / "listener").exists():
                break
            assert gateway.poll() is None
            time.sleep(0.1)
        assert load(out / "listener")["pid"] == gateway.pid
        ns = f"/proc/{gateway.pid}/ns/net"
        start = dict(
            run_id=slot["run_id"],
            attempt=name,
            route="CO55",
            input_sha256=slot["user_prompt_sha256"],
            canonical_model=core.plan.ROUTES["CO55"][2],
            effort="high",
            commit=core.plan.PIN,
            official=False,
            fixture=True,
            training_use="evaluation_only",
        )
        core.save(out / "start.json", start)
        core.save(
            out / "limits.json",
            dict(
                netns=ns,
                network=pc.network_id(ns),
                target=pc.platform_id(),
                allow_retry=False,
                fixture=True,
            ),
        )
        cfg = manage.config(slot, name)
        cfg["task"]["path"] = str(candidate)
        core.save(out / "trial_config.json", cfg)
        timing["runner_start"] = time.time()
        with (out / "runner.log").open("xb") as log:
            proc = runner(
                sp,
                Wire(),
                threading.Lock(),
                out,
                [
                    sys.executable,
                    "-B",
                    "-m",
                    manage.RUNNER,
                    "--config",
                    str(out / "trial_config.json"),
                ],
                cwd=root / "atlas",
                env=dict(os.environ, P1_LAUNCH=name, P1_PAIR_TRACE="1", P1_GUEST_ALERTS="1"),
                stdout=log,
                stderr=sp.STDOUT,
            )
        timing["runner_end"] = time.time()
        print("RUNNER", case, proc.returncode, count, flush=True)
    finally:
        gateway.terminate()
        gateway.wait(timeout=10)
        fake.unlink(missing_ok=True)
    assert not proc.returncode and count == 1
    assert not docker("ps", "-aq")
    timing["restore_start"] = time.time()
    note = load(out / "recovery/latest.json")
    raw = (out / "recovery" / (note["point"] + ".point")).read_bytes()
    progress, files = unpack(raw, note["identity"], note["point"])
    with fresh(img) as (cid, run, checked):
        assert cid != load(trial / "isolation.json")["container_id"]
        run("/usr/bin/python3", "-I", "-c", RESTORE, data=encode(json.loads(raw)["files"]))
        values = json.loads(run("/usr/bin/python3", "-I", "-c", CAPTURE))
        assert values == json.loads(raw)["files"]
        timing["restore_readback"] = time.time()
    timing["end"] = time.time()
    atomic(out / "times.json", encode(timing))
    print("RESTORED", case, len(files), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
