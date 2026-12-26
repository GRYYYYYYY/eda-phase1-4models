"""Validate the redacted Phase 1.2 snapshot without credentials or network access."""

import csv
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def check_totals(rows, totals):
    for key in ("gateway_posts", "tool_events", "total_input", "output_tokens",
                "agent_seconds", "seconds"):
        assert sum(row[key] for row in rows) == totals[key], key
    for index in (0, 1):
        assert sum(row["estimate_cny"][index] for row in rows) == totals["estimate_cny"][index]


def check_usage(row):
    normal = row["input_tokens"]
    write = row["cache_creation_input_tokens"]
    read = row["cache_read_input_tokens"]
    output = row["output_tokens"]
    assert all(isinstance(v, int) and v >= 0 for v in (normal, write, read, output))
    assert normal + write + read == row["total_input"]
    assert row["seconds"] >= row["agent_seconds"] > 0
    # Per-request upward rounding can add less than one micro-yuan per call.
    for price, estimate in zip((35, 56), row["estimate_cny"], strict=True):
        micro = normal * 28 + write * price + read * D("1.4") + output * 140
        assert 0 <= estimate * 1_000_000 - micro < row["gateway_posts"]


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable validation")
    plan = ROOT / "EDA_Phase1_4Models/phase1_96.csv"
    raw = ROOT / "docs/phase1_2/summary.json"
    data = json.loads(raw.read_bytes(), parse_float=D)
    assert data["schedule_sha256"] == hashlib.sha256(plan.read_bytes()).hexdigest()
    with plan.open(encoding="utf-8", newline="") as source:
        slots = [r for r in csv.DictReader(source) if r["pair_id"] == data["pair_id"]]
    assert [r["condition"] for r in slots] == ["A", "B"]
    assert all(r["route"] == "CO55" and r["design"] == "gcd" for r in slots)
    assert data["model"] == "anthropic/claude-opus-5.5"
    assert data["training_use"] == "evaluation_only"
    assert data["billing"] == "PENDING_REVIEW" and data["billing_verified"] is False
    assert data["prior_round_included"] is data["probe_included"] is False
    assert data["valid_pairs"] == 0 and data["unresolved_requests"] == 0
    rows = data["segments"]
    assert [(r["stage"], r["condition"], r["segment"]) for r in rows] == [
        ("redo", "A", 0), ("redo", "B", 0),
        *(("exploration", "B", n) for n in range(1, 8)),
    ]
    fields = ("final_qualified", "final_quality_score", "OTQ", "task_passed")
    for row in rows:
        check_usage(row)
        assert row["incorrect_full_claim"] == "NA"
        if row["condition"] == "A":
            assert all(row[k] == "NA" for k in fields)
        else:
            assert row["final_qualified"] is row["task_passed"] is False
            assert row["final_quality_score"] == row["OTQ"] == row["checkpoints"] == 0
    check_totals(rows[1:], data["B_including_exploration"])
    check_totals(rows, data["redo_including_exploration"])
    assert data["B_including_exploration"]["agent_seconds"] <= int(slots[1]["max_seconds"])
    print("CO55 GCD redo and 7 separate B segments verified. No valid pair. Billing pending.")


if __name__ == "__main__":
    main()
