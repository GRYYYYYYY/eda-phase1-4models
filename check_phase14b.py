"""Check the published Phase 1.4B aggregates offline with Python 3.10+."""

import csv
import hashlib
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLAN = "b8c3f28d771c88b524939a3b3f35c101e5f52bf84d6614c232ff437d5b2cdf15"
TABLE = "64df09a51f16c190601fadd4f8e93d61fd25cafd8f5e2f71cbaf97b958700c96"
# Sum of per-receipt cache-read rounding increments, in micro-CNY.
ROUNDING = {"A": D("99.2"), "B": D("19.2")}


def rows(name, digest):
    raw = (ROOT / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest, name
    return list(csv.DictReader(raw.decode("utf-8").splitlines()))


def check_schedule():
    schedule = rows("EDA_Phase1_4Models/phase1_96.csv", PLAN)
    assert len(schedule) == len({r["run_id"] for r in schedule}) == 96
    assert len({r["pair_id"] for r in schedule}) == 48
    pair = [r for r in schedule if r["pair_id"] == "p1v2-gcd-CO55-r1"]
    assert [r["condition"] for r in pair] == ["A", "B"]
    for r in pair:
        assert (r["route"], r["design"], r["client"]) == ("CO55", "gcd", "claude-code")
        assert r["requested_effort"] == "high" and r["training_use"] == "evaluation_only"
        assert r["max_seconds"] == "57600" and r["checkpoint_cap"] == "12"


def read_table():
    data = rows("docs/phase1_4b/comparison.csv", TABLE)
    arms = {"A": {}, "B": {}}
    for row in data:
        key = row["metric"]
        for arm, values in arms.items():
            assert key not in values
            v = row[arm]
            values[key] = None if v == "NA" else D(v)
            if v != "NA":
                assert values[key].is_finite()
                if row["unit"] == "bool":
                    assert values[key] in (0, 1)
        a, b = arms["A"][key], arms["B"][key]
        if a is None or b is None:
            assert row["B-A"] == "NA", key
        else:
            # Published inputs and differences are independently rounded to 9 places.
            assert abs(b - a - D(row["B-A"])) <= D("1e-9"), key
    assert len(data) == 66
    return arms


def check_arm(arm, r):
    assert r["received"] == r["gateway_count"] == r["requests"] + r["refused"]
    assert r["requests"] == r["writes"] + r["lost_delivery"]
    assert r["replays"] == r["unknown"] == 0
    assert r["tool_ids"] == r["executions"] + r["requested_not_started"]
    assert r["executions"] == r["workpoints"]
    assert r["max_response_tokens"] <= 32768 and r["max_request_bytes"] <= 3_000_000
    assert r["tool_model_overlap"] == r["backup_model_overlap"] == 0
    total = r["request_seconds"] + r["run_seconds"] + r["backup_seconds"]
    assert abs(total - r["union_seconds"]) <= D("2e-9")
    assert abs(r["union_seconds"] - r["after_seal_s"] - r["inside_s"]) <= D("1e-9")
    assert abs(r["inside_s"] + r["remaining_s"] - r["wall_s"]) <= D("1e-9")
    assert 0 < r["wall_s"] < 57600 and r["official_cpu_s"] > 0
    assert r["functional_pass"] == 13 and r["physical_pass"] < 15
    assert r["final_qualified"] == r["Q"] == 0
    assert r["setup_closed"] == 0 and r["wns_ns"] < 0
    assert r["first_cpu_s"] is None and r["first_ratio"] is None
    assert r["invoice"] is None
    common = (
        28 * r["input_tokens"]
        + 140 * r["output_tokens"]
        + D("1.4") * r["cache_read_input_tokens"]
        + ROUNDING[arm]
    )
    for label, rate in (("low", 35), ("high", 56)):
        micro = common + rate * r["cache_creation_input_tokens"]
        assert micro == r["estimated_CNY_" + label] * 1_000_000


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_schedule()
    arms = read_table()
    for name, row in arms.items():
        check_arm(name, row)
    a, b = arms["A"], arms["B"]
    assert (a["requests"], b["requests"]) == (237, 49)
    assert (a["physical_pass"], b["physical_pass"]) == (13, 10)
    assert a["original_grading_available"] == b["standalone_verification"] == 1
    assert b["original_grading_available"] == a["standalone_verification"] == 0
    assert a["registration_count"] == a["OTQ"] == a["task_passed"] == 0
    for key in (
        "registration_count", "unique_count", "duplicate_count",
        "qualified_count", "OTQ", "task_passed", "history_grading_s",
    ):
        assert b[key] is None, key
    assert a["lost_delivery"] == a["requested_not_started"] == 0
    assert b["lost_delivery"] == b["requested_not_started"] == 1
    assert a["after_seal_s"] == 0 < b["after_seal_s"]
    assert a["output_tokens"] + b["output_tokens"] == 974097
    low = a["estimated_CNY_low"] + b["estimated_CNY_low"]
    high = a["estimated_CNY_high"] + b["estimated_CNY_high"]
    assert (low, high) == (D("233.252990"), D("247.495841"))
    print("96 slots, 48 scheduled pairs, 66 public metrics checked")
    print(f"286 requests, 974097 output tokens, nominal CNY {low:.6f} to {high:.6f}")
    print("A graded, B file-only evaluation, original B OTQ unavailable, 0 valid pairs")


if __name__ == "__main__":
    main()
