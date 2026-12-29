"""Recompute Phase 1.4F aggregates and exercise the public tool-return validator."""

import csv
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

from phase14e.contract import enc, h
from phase14e.tool_binding import tool_returns

DATA = Path(__file__).resolve().parent / "docs" / "phase1_4f"
DIGEST = {
    "comparison.csv": "637d4a0e1b7b40bcbeb0adb42bfc18a319e0d98293b9fae5b29c33aa3ce1a3fc",
    "iterations.csv": "54f605cdfa6012878d554f3e3dd813642be5ec0608f9b54c4468b4ca27181416",
    "review.csv": "8dcc7ad81d768d2277f4db5c97426d51ebe3507dfaef898640a9acfa29e3ebee",
    "summary.json": "abf2e4605d0aebb6048e8f6e47e122524699235653849b2c95439aa91e0f91b4",
}


def load(name):
    raw = (DATA / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DIGEST[name], name
    if name.endswith(".csv"):
        return list(csv.DictReader(raw.decode().splitlines()))
    return json.loads(raw, parse_float=D)


def check_offline(summary):
    jobs, reviews = load("iterations.csv"), load("review.csv")
    expected = {(i, kind) for i in range(1, 6) for kind in ("short", "abort")}
    expected.update({(1, "long"), (2, "long")})
    assert len(jobs) == len(expected) == 12
    assert {(int(j["candidate"]), j["test"]) for j in jobs} == expected
    assert all(j["exit"] == j["live_requests"] == "0" for j in jobs)
    f = summary["offline"]
    elapsed = sum(D(j["elapsed_s"]) for j in jobs)
    assert elapsed.quantize(D(".000001")) == f["job_seconds"]
    assert f["mock"] == f["intents"] == f["receipts"] == 69
    assert f["mock"] + f["refused"] == f["cli_posts"] == 81
    assert f["points"] == f["visible"] == f["exec_start"] - 5 == 52
    assert [v // 30 for v in f["long_tool_s"]] == f["long_notifications"] == [62, 62]
    assert len(reviews) == 9
    assert [int(r["checks"]) for r in reviews[:3]] == [116, 43, 38]
    assert [r["result"] for r in reviews[3:8]] == ["BLOCKED"] * 4 + ["PASS"]
    assert sum(int(r["new_blockers"]) for r in reviews[3:8]) == 10
    assert reviews[-1]["result"] == summary["verdict"] and reviews[-1]["checks"] == "28"
    print(f'F0: {len(jobs)} offline jobs, {f["job_seconds"]} s, 5 reviews, no live requests')


def check_scores(summary):
    rows = load("comparison.csv")
    a, b = ({r["metric"]: r[arm] for r in rows} for arm in ("A", "B"))
    assert len(a) == len(rows) == 66
    assert all(r["B-A"] == "NA" for r in rows)
    for r in rows:
        assert int(r["available_n"]) == sum(r[k] != "NA" for k in ("A", "B"))
    assert summary["valid_pairs"] == 0 and summary["pair_denominator"] == 1
    assert summary["verdict"] == "INVALID_PAIR"
    assert (a["state"], b["state"]) == ("INFRA_FAILURE", "NOT_STARTED")
    assert b["requests"] == b["receipts"] == "0"
    for arm in (a, b):
        assert arm["score_trusted"] == "False"
        for key in ("Q", "OTQ", "task_passed", "final_qualified", "registration_count",
                    "cpu_ns", "setup_ns", "paid_micro", "actual_paid_CNY"):
            assert arm[key] == "NA", key
    copy = summary["diagnostic_copy"]
    assert copy["point"] == int(a["backups"]) and copy["model_requests"] == 0
    assert copy["functional"] == {"PASS": 13}
    assert copy["physical"] == {"PASS": 7, "FAIL": 4, "NOT_RUN": 4}
    assert copy["qualified"] is False and copy["Q"] == 0
    return a


def check_flow(summary, a):
    live = summary["A"]
    n = int(a["requests"])
    assert all(int(a[k]) == n for k in (
        "decisions", "requests_confirmed", "receipts", "distinct_receipts", "metered"
    ))
    assert live["writebacks"] == n == 239
    assert live["duplicates"] == live["unresolved"] == int(a["late_receipts"]) == 0
    assert live["client_posts"] == n + len(live["refusals"]) == live["bodies_read"] + 1
    assert live["refusals"] == ["tool_count", "already_closed"]
    assert live["max_request_bytes"] < live["refused_body_bytes"] < live["request_limit_bytes"]
    assert 0 < live["large_requests"] == 19 and live["slow_responses"] == 0
    assert live["max_response_s"] < summary["thresholds"]["response_s"]
    counts = live["tools_per_response"]
    assert sum(counts.values()) == n
    total = sum(int(k) * v for k, v in counts.items())
    assert total == int(a["tools"]) == int(a["executions"]) == int(a["backups"]) == 249
    assert sum(live["exits"].values()) == total == live["carried"] + 1
    assert total - live["exits"]["0"] == int(a["nonzero"]) == 14
    t = summary["timeout"]
    assert live["long_tools"] == int(a["timeouts"]) == int(a["recovered"]) == 1
    assert t["decision"] + 1 == t["carried_by"] == t["next_carried_by"] - 1 == 33
    assert t["tool"] + 1 == t["next_tool"] == 42 and t["next_exit"] == 0
    assert t["exit"] == 143 and t["empty"] and t["signals"] == {"TERM": 1, "KILL": 0}
    assert live["tool_limit_s"] <= t["duration_s"] < t["run_s"] < live["arm_limit_s"]
    assert t["cleanup_s"] > 0 and t["exec_to_ack_s"] > 0 and t["next_request_s"] > 0
    assert total - t["tool"] == 208 and a["self_repaired"] == "NA"
    print(f'A: {n} receipts, {total} tools, {live["carried"]} results in later sends')


def check_cost(summary, a):
    rate = summary["pricing"]
    fresh = int(a["input_tokens"])
    writes = int(a["cache_creation_input_tokens"])
    reads = int(a["cache_read_input_tokens"])
    output = int(a["output_tokens"])
    assert fresh + writes + reads == int(a["total_input"])
    assert writes == int(a["ephemeral_5m_input_tokens"])
    assert int(a["ephemeral_1h_input_tokens"]) == 0
    assert int(a["thinking_in_output"]) <= output
    # At 7/5 micro-CNY per token, each request contributes a rounding
    # correction determined entirely by its cache-read count modulo five.
    hist = summary["A"]["cache_read_mod5"]
    assert D(rate["read"]) == D(7) / 5 and len(hist) == 5
    assert sum(hist) == int(a["requests"])
    assert (reads - sum(i * n for i, n in enumerate(hist))) % 5 == 0
    fifths = 7 * reads + sum((-7 * i % 5) * n for i, n in enumerate(hist))
    assert fifths % 5 == 0
    base = fresh * rate["input"] + output * rate["output"] + fifths // 5
    for tier in ("low", "high"):
        estimate = base + writes * rate["write_" + tier]
        assert estimate == int(a["estimate_" + tier + "_micro"])
        assert D(estimate) / 1_000_000 == D(a["estimated_CNY_" + tier])
    print(f'Estimated CNY {a["estimated_CNY_low"]} to {a["estimated_CNY_high"]}, paid NA')


def check_time(summary, a):
    t = summary["timing_s"]
    # Cancellation and cleanup were both inside the timed tool interval.
    assert t["cancel"] == t["cleanup"] == summary["timeout"]["cleanup_s"]
    core = sum(t[k] for k in ("queue", "tool", "request", "backup"))
    wall = D(a["wall_s"])
    assert wall < summary["A"]["arm_limit_s"]
    assert D(a["solve_union_s"]) + D(a["unattributed_s"]) == wall
    tolerance = D("0.000003")  # component seconds rounded independently
    assert abs(core - D(a["solve_union_s"])) < tolerance
    assert abs(core + t["receive_to_intent"] - t["combined"]) < tolerance
    assert abs(t["combined"] + t["unallocated"] - wall) < tolerance


def synthetic_trial(case):
    """Two invented turns, no real client data. Mutate just one feature."""
    turns = [dict(role="user", content="fixture")]
    receipts = []
    for name in ("first", "second"):
        key = h(name.encode())
        call = dict(type="tool_use", name="mcp__eda__run", id=name, input={"command": name})
        reply = dict(type="tool_result", tool_use_id=name, content="sample")
        turns.append(dict(role="assistant", content=[call]))
        turns.append(dict(role="user", content=[reply]))
        receipts.append(dict(stop_reason="tool_use", tools=[key], commands={key: key}))
    receipts[1]["results"] = [dict(tool=h(b"first"), error=False, result=h(enc("sample")))]
    if case == "prior_extra":
        turns[2]["content"].append(dict(type="text", text="sample"))
    elif case == "missing_call":
        turns[3]["content"].clear()
    elif case == "missing_result":
        turns[4]["content"].clear()
    elif case == "extra_result":
        turns[4]["content"] *= 2
    elif case == "different_id":
        turns[4]["content"][0]["tool_use_id"] = "changed"
    elif case != "control":
        raise ValueError(case)
    try:
        current = tool_returns(turns, receipts)
    except ValueError as exc:
        return str(exc)
    assert current == [dict(tool=h(b"second"), error=False, result=h(enc("sample")))]
    return "accepted"


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    summary = load("summary.json")
    check_offline(summary)
    a = check_scores(summary)
    check_flow(summary, a)
    check_cost(summary, a)
    check_time(summary, a)
    expected = dict(control="accepted", different_id="tool_link")
    for case in ("prior_extra", "missing_call", "missing_result", "extra_result"):
        expected[case] = "tool_count"
    for case, reason in expected.items():
        assert synthetic_trial(case) == reason, case
    print("4 distinct tool_count cases, 2 controls passed")
    print("INVALID_PAIR: original A and B scores NA, 66 differences NA, diagnostic copy Q=0")


if __name__ == "__main__":
    main()
