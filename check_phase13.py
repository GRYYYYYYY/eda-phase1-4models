"""Check the public CO55 GCD B continuation using only the Python standard library."""

import csv
import hashlib
import json
from decimal import Decimal as D
from math import prod
from pathlib import Path

import check_phase12

ROOT = Path(__file__).resolve().parent
METRICS = ("die_area_um2", "perf_ns", "benchmark_energy_nj")


def quality(point, reference):
    assert point["qualified"] is True
    for group, count in (("functional", 13), ("physical", 15)):
        assert point[group]["passed"] == point[group]["total"] == count
    assert all(reference[k] > 0 and point[k] > 0 for k in METRICS)
    score = prod(reference[k] / point[k] for k in METRICS)
    assert abs(score - point["quality"]) < D("1e-12")
    return score


def check_scores(grade, cap):
    final = grade["final"]
    history = grade["checkpoints"]
    assert grade["grading_status"] == "complete" and grade["threshold"] == D("1.01")
    assert final["iter"] == "final" and grade["final_qualified"] is final["qualified"]
    assert len(history) == 2 <= cap
    assert quality(final, grade["reference"]) > 0
    assert final["quality"] == grade["final_quality_score"]
    assert all(history[-1][k] == final[k] for k in METRICS)
    horizon = final["cpu_ns"]
    assert type(horizon) is int and horizon > 0
    # Checkpoints contribute from registration onward. The final has no extra interval.
    cursor = qualified = 0
    best = area = D(0)
    for index, point in enumerate(history):
        t = point["cpu_ns"]
        assert point["iter"] == index and type(t) is int and cursor < t <= horizon
        area += best * (t - cursor)
        best = max(best, quality(point, grade["reference"]))
        qualified += int(point["qualified"])
        cursor = t
    area += best * (horizon - cursor)
    otq = round(area / horizon * qualified / len(history), 4)
    assert otq == grade["OTQ"]
    assert grade["task_passed"] is (grade["final_qualified"] and otq >= grade["threshold"])
    return otq


def check_signoff(values, final):
    assert values["corner"] == "tt_025C_1v80" and values["drc_count"] == 0
    assert 0 <= values["worst_effective_loss_mv"] <= values["threshold_mv"]
    for key in ("setup", "hold"):
        slack = values["official_" + key]
        assert values[key + "_met"] is (slack >= 0)
        assert round(slack, 5) == values["direct_" + key]
    assert values["setup_met"] is False and values["hold_met"] is True
    cycle = values["activity_period_ns"] - values["official_setup"]
    assert abs(values["effcp_ns"] - cycle) < D("1e-12")
    assert abs(cycle * values["avg_op_cycles"] - final["perf_ns"]) < D("1e-12")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable validation")
    check_phase12.main()
    baseline = json.loads((ROOT / "docs/phase1_2/summary.json").read_bytes(), parse_float=D)
    data = json.loads((ROOT / "docs/phase1_3/summary.json").read_bytes(), parse_float=D)
    plan = ROOT / "EDA_Phase1_4Models/phase1_96.csv"
    assert data["schedule_sha256"] == hashlib.sha256(plan.read_bytes()).hexdigest()
    with plan.open(encoding="utf-8", newline="") as f:
        slot, = (r for r in csv.DictReader(f) if r["run_id"] == data["run_id"])
    assert slot["pair_id"] == data["pair_id"] == baseline["pair_id"]
    assert slot["route"] == "CO55" and slot["design"] == "gcd" and slot["condition"] == "B"
    assert slot["training_use"] == data["training_use"] == "evaluation_only"
    assert data["model"] == baseline["model"] and data["official"] is False
    assert data["valid_pairs"] == 0 and data["scientific_status"] == "EXPLORATION"
    assert data["billing"] == "PENDING_REVIEW"
    policy = data["policy"]
    assert policy["name"] == "meter_only_v1" and policy["reserve_micro"] == 0
    assert all(policy[k] is None for k in ("single_cny", "slot_cny", "pair_cny"))
    assert policy["paid_retries"] is False and policy["concurrency"] == 1
    row, checks = data["segment"], data["integrity"]
    assert row["stage"] == "exploration" and row["condition"] == "B"
    assert row["segment"] == baseline["segments"][-1]["segment"] + 1
    assert row["gateway_posts"] == checks["responses"] and row["tool_events"] == checks["confirmed_workpoints"]
    assert row["paid_retry"] == checks["duplicate_requests"] == checks["unresolved_requests"] == 0
    assert checks["events"] == checks["acknowledged"] and checks["artifact_status"] == "VERIFIED"
    assert row["end_reason"] == "end_turn" and not row["timeout"] and not row["output_limited"]
    assert row["local_reductions"] == 0 and row["incorrect_full_claim"] is False
    assert row["wall_seconds"] >= row["seconds"] >= row["agent_seconds"] + row["verifier_seconds"]
    check_phase12.check_usage(row)
    total = data["B_including_exploration"]
    check_phase12.check_totals([baseline["B_including_exploration"], row], total)
    assert total["agent_seconds"] <= int(slot["max_seconds"])
    grade = data["grade"]
    otq = check_scores(grade, int(slot["checkpoint_cap"]))
    check_signoff(data["signoff"], grade["final"])
    print(f"CO55 GCD B exploration verified. Final quality {grade['final_quality_score']:.6f}, "
          f"OTQ {otq:.4f}, task_passed={grade['task_passed']}. No new official pair.")


if __name__ == "__main__":
    main()
