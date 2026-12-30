"""Check the Phase 1.4I public aggregates offline with Python 3.10+."""

import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "docs" / "phase1_4i"


def rows(name):
    with (ROOT / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def verify_meter(meter, arm):
    usage = meter["usage"]
    assert all(arm[k] == str(n) and n >= 0 for k, n in usage.items())
    # Reading a cached token costs 7/5 micro-CNY. Reconstruct the sum of
    # per-request ceilings from the distribution of token counts modulo 5.
    bins = meter["cache_read_mod5"]
    assert len(bins) == 5 and min(bins) >= 0 and sum(bins) == int(arm["receipts"])
    remainder = sum(i * n for i, n in enumerate(bins))
    groups, rem = divmod(usage["cache_read_input_tokens"] - remainder, 5)
    assert rem == 0 and groups >= 0
    reads = 7 * groups + sum(n * ((7 * i + 4) // 5) for i, n in enumerate(bins))
    common = 28 * usage["input_tokens"] + 140 * usage["output_tokens"] + reads
    for price, label in [(35, "estimated_low"), (56, "estimated_high")]:
        assert (
            common + price * usage["cache_creation_input_tokens"]
            == Decimal(arm[label]) * 1_000_000
        )
    assert arm["attributable_actual"] == "NA"


def main():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    data = json.loads((ROOT / "summary.json").read_bytes())
    assert set(data["files"]) == {"comparison.csv", "offline.csv"}
    for name, digest in data["files"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
    offline = rows("offline.csv")
    assert [(x["profile"], x["arm"]) for x in offline] == [
        ("mini", "A"),
        ("mini", "B"),
        ("tooltime", "A"),
        ("expire", "A"),
        ("late", "A"),
        ("fault1", "A"),
    ]
    assert all(
        x["real"] == x["pending"] == "0"
        and int(x["sent_mock"])
        == int(x["receipts"])
        == int(x["writes"]) + int(x["booked_only"])
        for x in offline
    )
    assert sum(int(x["receipts"]) for x in offline) == 20
    assert all(
        x["Q"] == x["OTQ"] == "0.0" and x["sealed"] == "True" for x in offline[:5]
    )
    assert offline[4]["booked_only"] == "1" and offline[5]["stop"] == "result_id"
    assert data["offline"] == dict(
        annotated_writes=12,
        next_requests=10,
        restart_denied=True,
        restart_delta=[0] * 4,
    )
    comparison = rows("comparison.csv")
    a, b = ({r["metric"]: r[arm] for r in comparison} for arm in "AB")
    assert len(a) == len(comparison) and all(r["B_minus_A"] == "NA" for r in comparison)
    assert data["verdict"] == "INVALID_PAIR" and not data["original_judge_started"]
    assert a["state"] == "SESSION_INVALIDATED" and b["state"] == "NOT_STARTED"
    assert (
        a["original_complete"]
        == a["verifier_started"]
        == a["verifier_complete"]
        == "False"
    )
    for metric in ("Q", "OTQ", "final_qualified", "task_passed", "registrations_total"):
        assert a[metric] == b[metric] == "NA"
    for metric in ("intents", "confirmed_sent", "receipts", "captures", "writes"):
        assert a[metric] == "208" and b[metric] == "0"
    for metric in (
        "duplicates",
        "pending",
        "paid_retries",
        "replay",
        "tool_timeout",
        "manual_interventions",
    ):
        assert a[metric] == b[metric] == "0"
    assert a["points"] == a["tools_completed"] == "219"
    assert (
        int(a["tools_completed"]) + int(a["tool_unknown_exit"])
        == int(a["tools_started"])
        == 220
    )
    assert a["unsent_refusals"] == "1" and int(a["max_request_bytes"]) < 4 * 1024**2
    clock = data["clock"]
    assert clock["state"] == "complete" and clock["reason"] == "failed"
    assert (
        Decimal(a["solve_wall_s"]) * 10**9
        == clock["wall_ns"]
        < clock["limit_s"] * 10**9
    )
    assert Decimal(a["cpu_s"]) * 10**9 == clock["cpu_ns"]
    incident = data["incident"]
    assert incident["reason"] == "unreaped_group" and incident["confirmed"]
    assert incident["leader_absent_samples"] == 3 and incident["cpu_ticks_gained"] > 0
    assert 0 < incident["tool_elapsed_ms"] < 1000 * incident["tool_limit_s"]
    assert (
        incident["signals"] == {"TERM": 1, "KILL": 0} and incident["empty_scans"] == 4
    )
    assert (
        len(incident["empty_gaps_ns"]) == 3
        and min(incident["empty_gaps_ns"]) >= 60_000_000
    )
    assert (
        incident["inbound_refused"] == "already_closed"
        and not incident["external_send_after_fault"]
    )
    verify_meter(data["meter"], a)
    print(
        "Phase 1.4I OK. 208 settled, 219 of 220 tools returned, B not started. INVALID_PAIR."
    )


if __name__ == "__main__":
    main()
