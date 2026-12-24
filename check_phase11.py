"""Check the public Phase 1.1 extract offline, with Python 3.10+."""
import csv
import hashlib
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent
EXTRACT = BASE / "docs/phase1_1"
sys.path.insert(0, str(BASE / "phase1_4models"))
from adapters import IDS
from core import SLOTS, plan


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    result = json.loads((EXTRACT / "summary.json").read_text())
    assert result["schedule_sha256"] == hashlib.sha256(plan.MANIFEST.read_bytes()).hexdigest()
    generated = plan.generate(plan.frozen())
    plan.verify(generated)
    assert SLOTS == [{k: str(v) for k, v in x.items()} for x in generated]
    assert result["upstream"] == plan.PIN
    assert result["status"] == "PARTIAL" and result["scope"] == "offline_controls_and_metadata"
    assert result["model_attempts"] == 0 and result["training"] is False
    assert result["api_paid"] == result["subscription_usage"] == "NA"
    pilot = [x for x in SLOTS if x["phase"] == "pilot"]
    assert len(pilot) == 8 and all(x["design"] == "gcd" for x in pilot)
    with (EXTRACT / "routes.csv").open(newline="") as f:
        routes = list(csv.DictReader(f))
    assert [x["route"] for x in routes] == [x["route"] for x in pilot[::2]]
    for r in routes:
        pair = [x for x in pilot if x["route"] == r["route"]]
        assert r["condition_order"] == "".join(x["condition"] for x in pair)
        assert r["candidate"] == IDS[r["route"]] and r["observed"] == "unknown"
        assert r["probe"] == "BLOCKED_EVIDENCE" and r["pair"] == "missing"
        assert r["probe_attempts"] == r["attempted_slots"] == r["valid"] == "0"
    assert result["unit_tests_passed"] == 43
    fixtures = result["client_loopback"]
    assert fixtures["mode"] == "LOCAL_FIXTURE" and fixtures["provider_requests"] == 0
    for route, case in zip(routes, fixtures["cases"], strict=True):
        assert case["route"] == route["route"]
        assert case["client"] == ("claude" if route["route"].startswith("C") else "codex")
        assert case["mock_requests"] == 2 and case["tool_return"] is True and case["confirmed"] is True
    metadata = result["anonymous_metadata"]
    assert metadata["mode"] == "METADATA_ONLY" and metadata["model_calls"] == 0
    assert metadata["anonymous_catalog"] == [IDS["CO55"], IDS["CF52"]]
    assert metadata["balance_no_auth"] == 401 and metadata["permission"] == "unknown"
    assert metadata["metadata_gets"] == 2 and metadata["denied"] == 4
    print("4 local CLI challenges, 2 anonymous metadata GETs, 4 denials. No inference.")
    assert result["synthetic_bridge_exits"] == [0, 1, 17, 124, 0]
    assert result["matched_image_layers"] == 52
    assert [x["control"] for x in result["controls"]] == ["noop", "oracle"]
    for x in result["controls"]:
        oracle = x["control"] == "oracle"
        assert x["grading_status"] == "complete" and x["runner_exit"] == 0
        assert x["final_qualified"] is oracle and x["final_quality_score"] == int(oracle)
        total = x["trajectory_horizon_cpu_ns"]
        stamps = x["checkpoint_cpu_elapsed_ns"]
        assert total > 0 and len(stamps) == x["verified_history_count"] == int(oracle)
        # Only these two controls have zero points or one point at unit quality.
        assert all(0 <= t <= total for t in stamps)
        area = (total - stamps[0]) / total if oracle else 0.0
        assert abs(area - x["otq_score"]) <= 0.00005001
        assert x["task_passed_threshold"] == 1.01
        assert x["task_passed"] is (oracle and area >= x["task_passed_threshold"])
        if oracle:
            with (BASE / "published/supplemental_odb.csv").open(newline="") as f:
                ref = next(row for row in csv.DictReader(f) if row["design"] == "gcd")
            assert x["odb_sha256"] == ref["odb"]
            checks = x["checks"]
            for key, count in (("gate", 115), ("functional", 13), ("physical", 15)):
                assert checks[key] == [count, count]
            assert checks["drc"] == 0
        print(x["control"], "OTQ", round(area, 8))
    print("2 offline controls match. Live probes 0/4, pilot slots 0/8, pairs 0/4.")


if __name__ == "__main__":
    main()
