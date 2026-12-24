"""Strict offline evidence checks. Does not unlock manage.py or import attempts."""

from pathlib import Path
import re
import json
import argparse
import core
from cpu_docker import verify
from cpu_docker.vm.image_record import equivalent


def console(path):
    t = (path / "console.log").read_text()
    assert "DOCKER_SMOKE_PASS" in t and "CHECK_RC=0" in t and "Power down" in t
    assert not any(
        tag in t
        for tag in [
            "Kernel panic",
            "can't unmount",
            "detected stalls",
            "CHECK_RC=1",
            "Traceback (most recent call last)",
        ]
    )
    targets = re.findall(r"^PLATFORM ([0-9a-f]{64}) PRIVATE_PROC True$", t, re.M)
    assert len(targets) == 1 and "prjquota" in t and "Cgroup Version: 2" in t
    assert re.search(r"^overlay\s+31457280\s+", t, re.M)
    assert "1600000 100000\n25769803776\n4096\n" in t
    return targets[0], t


def audit_clock(trial, oracle, expected_odb):
    """Recompute the area for the zero- or one-point fixed GCD controls only."""
    clock = core.load(trial / "agent_clock_end.json")["clock"]
    rubric = core.load(trial / "verifier/rubric_result.json")
    stamps = [
        json.loads(line)
        for line in (trial / "verifier/stamps.jsonl").read_text().splitlines()
    ]
    assert clock["trial_id"] == trial.name + "__env" and clock["allocated_cpus"] == 16
    start, end = clock["start"], clock["end"]
    duration = end["cpu_ns"] - start["cpu_ns"]
    assert duration == rubric["trajectory_horizon_cpu_ns"] and duration > 0
    assert (
        len(stamps)
        == rubric["verified_history_count"]
        == rubric["admitted_history_count"]
        == int(oracle)
    )
    area = 0.0
    if oracle:
        (stamp,) = stamps
        assert stamp["seq"] == 1
        assert all(start[k] <= stamp[k] <= end[k] for k in ["cpu_ns", "mono_ns"])
        odb = trial / "agent/checkpoint_inputs/iter_000/out/6_final.odb"
        assert stamp["path"] == "/logs/agent/checkpoint_inputs/iter_000/out/6_final.odb"
        assert (
            stamp["size"] == odb.stat().st_size
            and verify.digest(odb) == stamp["sha256"] == expected_odb
        )
        assert (
            core.load(trial / "verifier/final_checks.json")["input_odb_sha256"]
            == expected_odb
        )
        assert rubric["history_envelope"] == [0, 1]
        area = (end["cpu_ns"] - stamp["cpu_ns"]) / duration
    assert rubric["otq_available"] is True
    assert (
        abs(area - rubric["history_qualified_score"]) < 1e-9
        and abs(area - rubric["otq_score"]) <= 0.00005001
    )
    return area


def controls(path):
    target, t = console(path)
    assert "CALIBRATION_ACCEPTED" in t
    old = {
        r["design"]: r["odb"]
        for r in core.rows(core.ROOT.parent / "published/supplemental_odb.csv")
    }
    rows = []
    for f in sorted((path / "raw/trials").glob("gcd-*.json")):
        m = core.load(f)
        assert m["target"] == target and m["exit"] == 0
        row = verify.check_trial(f, old)
        assert row["status"] == "EXPECTED" and row["layer_bytes"] == 30 * 2**30
        assert row["cpu_seconds"] > 0
        if row["check"] == "oracle":
            assert row["same_odb"] and row["checkpoints"] >= 1
        row["otq_recomputed"] = audit_clock(
            f.with_suffix(""), row["check"] == "oracle", old["gcd"]
        )
        rows.append(row)
    assert [r["check"] for r in rows] == ["noop", "oracle"]
    assert rows[0]["container"] != rows[1]["container"]
    folder = path / "raw"
    if not list(folder.glob("image-*.json")):
        folder = path.parent
    layers = equivalent(rows, folder)
    return dict(target=target, controls=rows, matched_layers=layers)


def relay(path):
    target, t = console(path)
    assert "SYNTHETIC_BRIDGE_PASS" in t
    data = core.load(path / "raw/network.json")
    assert data["target"] == target and data["connections_permitted"] is False
    clients = data["cli"]
    assert {k: v["version"] for k, v in clients.items()} == {
        "ssy": "2.1.355",
        "chatgpt": "0.179.0",
    }
    for k in ["netns", "rules"]:
        assert clients["ssy"][k] != clients["chatgpt"][k]
    events = core.load(path / "raw/bridge.json")
    assert events["model_calls"] == 0 and events["synthetic"] is True
    assert events["network_mode"] == "none"
    assert core.load(path / "raw/relay_namespaces.json") == [
        "ssy",
        "chatgpt",
        "ssy",
        "chatgpt",
        "ssy",
    ]
    codes = [x["exit"] for x in events["events"]]
    assert codes == [0, 1, 17, 124, 0]
    return dict(target=target, clients=clients, synthetic_exit=codes)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    p = argparse.ArgumentParser()
    p.add_argument("gcd", type=Path)
    p.add_argument("bridge", type=Path, nargs="?")
    args = p.parse_args()
    core.verify()
    a = controls(args.gcd)
    if args.bridge:
        b = relay(args.bridge)
        assert "GCD_RECHECK True" in (args.bridge / "console.log").read_text()
        assert a["target"] == b["target"]
        a.update(b)
    print(json.dumps(a, indent=2))
