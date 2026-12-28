"""Recompute published Phase 1.4D aggregates offline. Python 3.10+ standard library."""

import csv
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

import check_phase14c
from phase14c import transport

DATA = Path(__file__).resolve().parent / "docs/phase1_4d"
DIGEST = {
    "comparison.csv": "821631e481a3dcb2ff546794127972093a916f041798c72b61e78c60f3565963",
    "joint.csv": "87909effc08ef87155b6c35b4405989b554b2a1cf06487a3d32d037ad2286229",
    "summary.json": "553fab7a4f75a61e26e0c7103f4addbabf5deea1df2757e385124f3385ae8627",
}


def load(name):
    raw = (DATA / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DIGEST[name], name
    if name.endswith(".json"):
        return json.loads(raw)
    return list(csv.DictReader(raw.decode().splitlines()))


def check_joint(rows, mock):
    remaining = {(stage, arm) for stage in ("initial", "recheck") for arm in "AB"}
    for row in rows:
        remaining.remove((row["round"], row["arm"]))
        x = {k: D(v) for k, v in row.items() if k not in ("round", "arm")}
        assert 3_000_000 < x["request_bytes"] <= transport.REQUEST
        assert 0 < x["response_bytes"] <= transport.RESPONSE
        assert x["joint_seq"] == x["prior_tools"] + 1 == x["executions"] == 39
        assert x["comments"] == 28 and 1.5 <= x["first_comment_s"] < 3
        assert 11 <= x["max_gap_s"] < 13
        assert 330 <= x["hold_s"] <= x["first_event_s"] <= x["last_event_s"]
        assert x["last_event_s"] <= x["committed_s"] <= x["flushed_s"]
        assert x["target_execution_count"] == x["tool_return"] == x["client_final"] == 1
        assert x["pending"] == x["repeat"] == x["real"] == 0
        assert x["mock"] == x["executions"] + 1
    assert not remaining
    per = mock["per_round"]
    for stage in ("initial", "recheck"):
        assert sum(int(x["mock"]) for x in rows if x["round"] == stage) == per["joint"]
    assert 2 * sum(per[k] for k in ("joint", "component", "boundary", "negative")) == mock["total"] == 214
    assert 2 * per["deliberately_unresolved"] == mock["deliberately_unresolved"] == 22


def cost(usage):
    # Each request rounds its cache read cost up to whole micro-CNY.
    # For 7/5 per token the total rounding depends only on five remainder counts.
    bins = usage["cache_read_mod_5_counts"]
    assert len(bins) == 5 and all(type(n) is int and n >= 0 for n in bins)
    assert sum(bins) == usage["decisions"]
    assert sum(i * n for i, n in enumerate(bins)) % 5 == usage["read"] % 5
    pad = sum((-7 * i % 5) * n for i, n in enumerate(bins))
    read, remainder = divmod(7 * usage["read"] + pad, 5)
    assert remainder == 0 and 0 <= usage["thinking_in_output"] <= usage["output"]
    fixed = 28 * usage["base"] + 140 * usage["output"] + read
    write = usage["write_5m"] + usage["write_1h"]
    low, high = (fixed + rate * write for rate in (35, 56))
    assert (low, high) == (usage["low_micro"], usage["high_micro"])
    return D(low) / 1_000_000, D(high) / 1_000_000


def check_delivery(a, summary):
    d = summary["delivery"]
    counts = d["returns"]
    assert a["received"] == a["sent"] + a["refused"] == 254
    assert a["refused"] == d["local_after_hold"] == d["local_meter"] + d["local_identity"]
    assert a["intent"] == a["distinct"] == a["sent"] == a["confirmed"] == 247
    assert a["confirmed"] == a["receipts"] == a["writes"] == d["requested_tools"]
    assert a["replay"] == a["pending"] == d["duplicate"] == d["late_paid_receipts"] == 0
    assert sum(counts.values()) == d["requested_tools"]
    assert counts["exact"] + counts["persisted_preview"] == a["closed"] == 244
    assert a["previews"] == counts["persisted_preview"] == 1
    assert a["requested_not_started"] == counts["no_execution"] == 1
    assert a["executions_started"] == a["executions"] == d["requested_tools"] - 1
    assert a["workpoints"] == a["executions_with_point"] == 245
    assert a["executions"] - a["workpoints"] == a["wrapper_nonzero_without_point"] == 1
    assert a["tool_return_gaps"] == a["writes"] - a["closed"] == 3
    losses = summary["mcp"]
    assert [x["decision"] for x in losses] == [136, 246]
    assert len(losses) == a["mcp_timeout"] == counts["MCP_IDLE_1800"]
    for x in losses:
        assert x["next_decision"] == x["decision"] + 1
        assert abs(x["idle_to_error_post_s"] - 1800) < 1
        assert x["return_after_next_intent_s"] > 0
    first, last = losses
    assert first["wrapper_code"] == 0
    assert first["point_after_next_intent_s"] > first["return_after_next_intent_s"]
    assert last["wrapper_code"] == 125 and last["point_after_next_intent_s"] is None
    assert a["terminal"] == "False" and summary["backup_failures"] == 6


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_phase14c.main()
    s = load("summary.json")
    check_joint(load("joint.csv"), s["mock"])
    rows = load("comparison.csv")
    assert len(rows) == len({r["metric"] for r in rows}) == 85
    assert all(r["B-A"] == "NA" for r in rows)
    b = {r["metric"]: r["B"] for r in rows}
    assert b["state"] == "NOT_STARTED" and b["sent"] == "0"
    assert all(b[k] == "NA" for k in ("Q", "OTQ", "final_qualified", "task_passed"))
    words = {"NA", "False", "True", "FAIL", "PASS", "INTERRUPTED"}
    a = {r["metric"]: r["A"] if r["A"] in words else D(r["A"]) for r in rows}
    check_delivery(a, s)
    assert a["state"] == "INTERRUPTED" and a["protocol_ok"] == "False"
    assert s["verdict"] == {"status": "INVALID_PAIR", "valid_pairs": 0, "checklist_effect": None}
    assert a["original_grading_available"] == "True" and a["functional_pass"] == 13
    assert a["physical_pass"] + s["signoff"]["physical_failures"] + 1 == 15
    assert a["lvs"] == "FAIL" and a["hold_ns"] > 0 and a["wns_ns"] < 0
    assert a["official_cpu_s"] * 10**9 == s["signoff"]["cpu_ns"] > 0
    assert a["registration_count"] == a["unique_count"] == a["OTQ"] == 0
    assert a["first_cpu_s"] == a["first_ratio"] == "NA"
    assert a["final_qualified"] == a["task_passed"] == "False" and a["Q"] == 0
    assert a["max_bytes"] + a["minimum_headroom"] == transport.REQUEST
    assert max(a["max_bytes"], s["delivery"]["local_max_bytes"]) <= 3_000_000
    assert a["longest_s"] <= 300 and round(s["transport"]["intent_to_capture"], 3) < 328.784
    for exposure in ("large", "long", "intersection", "historical"):
        assert a[exposure + "_closed"] == a[exposure + "_exposed"] == 0
    union = (a["request_seconds"] + a["run_seconds"] + a["backup_seconds"]
             - a["tool_model_overlap"] - a["backup_model_overlap"])
    assert abs(union - a["union_seconds"]) < D("0.000001") and union <= a["wall_s"]
    u, subset = s["usage"], s["after_first_loss"]
    assert u["decisions"] == a["sent"] and u["base"] == a["input_tokens"]
    assert u["read"] == a["cache_read_input_tokens"] and u["output"] == a["output_tokens"]
    assert u["write_5m"] == a["cache_creation_input_tokens"] and u["write_1h"] == 0
    assert u["base"] + u["read"] + u["write_5m"] + u["output"] == 51_038_611
    ctx = s["context"]
    assert ctx["largest_context"] + transport.OUT == ctx["max_context_with_reserve"] <= transport.CONTEXT
    assert ctx["max_output"] <= transport.OUT and a["actual_paid_CNY"] == "NA"
    low, high = cost(u)
    assert (low, high) == (a["estimated_CNY_low"], a["estimated_CNY_high"])
    assert subset["decisions"] == u["decisions"] - s["mcp"][0]["decision"]
    assert cost(subset) == (D("103.544416"), D("118.094749"))
    print("Phase 1.4D: four joint controls passed, 214 mock receptions")
    print(f"247 live receipts, 244 tool returns, nominal CNY {low} to {high}")
    print("A graded Q=0 OTQ=0, B NOT_STARTED, INVALID_PAIR, all 85 differences NA")


if __name__ == "__main__":
    main()
