"""Check the public snapshot using Python 3.10+, without EDA tools or network."""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parent
PLAN = BASE / "EDA_Phase1_4Models"
PUB = BASE / "published"
sys.path.insert(0, str(BASE / "phase1_4models"))
import core
from adapters import IDS


def records(name):
    with (PUB / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def index(data, key):
    result = {r[key]: r for r in data}
    assert len(result) == len(data), key
    return result


def verify_files(root):
    for line in (root / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        path = root / name
        assert path.resolve().is_relative_to(root)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name


def verify_schedule():
    subprocess.run([sys.executable, "-B", str(PLAN / "plan.py")], check=True)
    runs = records("runs.csv")
    assert len(runs) == len(core.SLOTS) == 96
    for planned, row in zip(core.SLOTS, runs, strict=True):
        assert planned.items() <= row.items()
        assert row["status"] == (
            "NOT_STARTED" if row["phase"] == "pilot" else "SCHEDULED_ONLY"
        )
        assert row["qualified"] == row["quality"] == row["cost"] == "NA"
    assert not records("attempts.csv")
    assert core.metrics(runs)["delivery"] == "NA"
    assert len(records("groups.csv")) == 32
    pairs = records("paired.csv")
    assert len(pairs) == 48 and pairs == core.pairs(runs)
    assert all(r["outcome"] == "missing" for r in pairs)
    models = index(records("models.csv"), "route")
    assert {k: v["request_id"] for k, v in models.items()} == IDS
    for k, m in models.items():
        assert m["status"] == "BLOCKED_MODEL" and m["observed"] == "unknown"
        assert m["canonical_model"] == core.plan.ROUTES[k][2]
    print("96 scheduled slots, 48 missing pairs, 0 live model attempts")


def verify_controls():
    attempts = records("docker.csv")
    costs = index(records("accounting.csv"), "trial")
    assert len(attempts) == len(costs) == 15
    assert set(index(attempts, "trial")) == set(costs)
    assert Counter(r["status"] for r in attempts) == {"EXPECTED": 9, "NA": 6}
    last = {}
    for r in sorted(attempts, key=lambda item: item["started"]):
        last[r["design"], r["check"]] = r
        c = costs[r["trial"]]
        assert c["model_calls"] == "0" and c["runner_s"] == r["seconds"]
        if r["status"] == "NA":
            assert r["quality"] == "NA" and r["reason"]
    errors = [r for r in attempts if r["reason"] == "ORACLE_EXECUTION_FAILED"]
    assert sorted(r["agent_error_exit"] for r in errors) == ["1", "126"]
    assert all(r["exit"] == "0" and float(r["raw_reward"]) == 0 for r in errors)
    accepted = index(records("controls.csv"), "trial")
    assert set(last) == {(d, c) for d in core.plan.DESIGNS for c in ("noop", "oracle")}
    assert accepted == {r["trial"]: r for r in last.values()}
    assert set(accepted) == {k for k, v in costs.items() if v["category"] == "control"}
    judgments = index(core.load(PUB / "judgments.json"), "trial")
    provenance = index(
        [json.loads(s) for s in (PUB / "provenance.jsonl").read_text().splitlines()],
        "trial",
    )
    baseline = index(records("supplemental_odb.csv"), "design")
    assert accepted.keys() == judgments.keys() == provenance.keys()
    for name, r in accepted.items():
        j, p = judgments[name], provenance[name]
        oracle = r["check"] == "oracle"
        assert r["status"] == "EXPECTED" and r["exit"] == "0"
        assert j["state"] == "sealed-before-test-upload"
        assert j["final_quality_available"] and j["final_qualified"] is oracle
        assert r["qualified"] == str(oracle)
        assert j["final_quality_score"] == float(r["quality"]) == int(oracle)
        assert j["otq_score"] == float(r["otq"])
        assert j["task_passed"] is False and r["task_passed"] == "False"
        assert j["task_passed_threshold"] == 1.01
        assert j["network_mode"] == "none" and j["allocated_cpus"] == 16
        assert j["memory_bytes"] == 24 * 2**30 and j["pids_limit"] == 4096
        assert int(r["layer_bytes"]) == 30 * 2**30
        assert j["actual_image_id"] == r["image_id"]
        assert p["report"] == j["rubric_sha256"]
        if oracle:
            assert r["odb"] == p["odb"] == baseline[r["design"]]["odb"]
        else:
            assert p["odb"] is None and r["odb"] == "NA"
    seconds = sum(float(r["seconds"]) for r in accepted.values())
    print(
        f"8/8 controls match, 4 ODB digests agree, {seconds:.1f} cumulative runner seconds"
    )


def verify_fixtures():
    for filename in ("cli", "cli-repeat", "cli-final"):
        lines = (PUB / "fixtures" / (filename + ".jsonl")).read_text().splitlines()
        clients = index([json.loads(line) for line in lines], "route")
        assert clients.keys() == IDS.keys()
        for key, item in clients.items():
            assert (
                item["mode"] == "LOCAL_FIXTURE" and item["network"] == "loopback-only"
            )
            assert (
                item["file_ok"]
                and item["exit"] == 0
                and item["requests"][-1]["tool_return"]
            )
            for req in item["requests"]:
                assert (
                    req["exact_prompt"]
                    and req["model"] == IDS[key]
                    and req["effort"] == "high"
                )
    b = core.load(PUB / "fixtures/bridge.json")
    assert b["synthetic"] and b["network_mode"] == "none" and b["model_calls"] == 0
    assert [x["exit"] for x in b["events"]] == [0, 1, 17, 124, 0]
    assert b["events"][0]["result_sha256"] == b["events"][-1]["result_sha256"]
    print("Local CLI fixtures and synthetic Docker bridge records agree")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    verify_files(PLAN)
    verify_files(PUB)
    verify_schedule()
    verify_controls()
    verify_fixtures()
