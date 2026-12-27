"""Recompute public Phase 1.4C aggregates offline. Python 3.10+ standard library."""

import csv
import hashlib
import json
from itertools import product
from pathlib import Path

import check_phase14b
from phase14c import transport

DATA = Path(__file__).resolve().parent / "docs/phase1_4c"
DIGEST = {
    "boundaries.csv": "2202b72b809fdfa8d9509876d6a688067fc062f1aa946f210de280fe37676e37",
    "counts.json": "2ae38faf9e12651feef4ad452784b6eb8a90ad004c6833f67dfaaa9745a42b13",
    "long.csv": "4c721701c1eda10e55c122813e2b9e3209b66027ea1f003086889c35c56de103",
    "scenarios.csv": "407e42f9dea6126f34822c7a65529b718022a977c4d6059c0143fd65fc49ce2a",
}
LONG = {"first290", "first330", "noheaders", "idle", "flow", "buffered"}


def load(name):
    raw = (DATA / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DIGEST[name], name
    if name.endswith(".json"):
        return json.loads(raw)
    return list(csv.DictReader(raw.decode().splitlines()))


def boundaries():
    sizes = [2_999_217, 2_999_999, 3_000_000, 3_000_001, 3_001_908,
             4_194_303, 4_194_304, 4_194_305]
    caps = {"legacy": 3_000_000, "candidate": 4_194_304}
    expected = set(product(caps, "AB", sizes))
    admitted = 0
    for r in load("boundaries.csv"):
        variant, n = r["version"], int(r["request_bytes"])
        expected.remove((variant, r["arm"], n))
        assert int(r["cap"]) == caps[variant]
        allowed = n <= caps[variant]
        assert int(r["upstream"]) == int(allowed) and int(r["real"]) == 0
        assert r["upstream_exact"] == ("1" if allowed else "NA")
        admitted += int(allowed)
    assert not expected and admitted == 20
    return admitted


def long_dialogues(index):
    expected = {("legacy", "long"), ("candidate", "long"), ("candidate", "overcap")}
    for r in load("long.csv"):
        version, name = r["variant"], r["scenario"]
        expected.remove((version, name))
        case = index[version, "A", name]
        cap = 3_000_000 if version == "legacy" else transport.REQUEST
        assert r["posts"] == case["posts"] and r["received"] == case["mock_received"]
        assert int(r["post_39_bytes"]) == 3_001_908
        assert int(r["peak_admitted"]) <= cap
        assert int(r["admitted_over_3M"]) == int(r["received"]) - 38
        if r["first_refusal"] == "NA":
            assert (version, name, int(r["peak_admitted"])) == ("candidate", "long", 3_631_748)
            assert (case["executions"], case["original_final_event"]) == ("46", "1")
        else:
            assert int(r["first_refusal"]) > cap
            assert case["upstream_reason"] == "input_cap" and case["original_final_event"] == "0"
    assert not expected


def timing(index):
    for name in LONG:
        old, new = (index[v, "B", name] for v in ("legacy", "candidate"))
        for row in (old, new):
            first, last = float(row["mock_first_frame_s"]), float(row["mock_last_frame_s"])
            gap = float(row["max_mock_gap_s"])
            if name in ("flow", "buffered"):
                assert first < 1 and last > 330 and gap < 30
            elif name == "idle":
                assert first < 1 and gap > 310
            else:
                expected = 290 if name == "first290" else 330
                assert expected <= first < expected + 2
        assert int(new["heartbeat_comments"]) > 0 and new["synthetic_s"] == "NA"
        assert float(new["commit_host_s"]) <= float(new["verified_delivery_host_s"])
        assert float(new["first_tool_s"]) > float(new["mock_last_frame_s"])
        assert (new["mock_received"], new["write_success"], new["executions"],
                new["original_final_event"]) == ("2", "2", "1", "1")
        if name == "first290":
            assert old["original_final_event"] == "1"
        else:
            assert 300 < float(old["synthetic_s"]) < float(old["mock_last_frame_s"])
            assert old["client_class"] == "unexpected model"
            assert (old["write_lost"], old["executions"]) == ("1", "0")
    for name in ("buffered", "header"):
        a = index["ablation", "B", name]
        assert (a["heartbeat_comments"], a["write_lost"], a["executions"]) == ("0", "1", "0")
        assert a["client_class"] == "local_synthetic"


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_phase14b.main()
    historical = check_phase14b.read_table()
    assert historical["A"]["max_request_bytes"] == 2_999_217
    assert historical["B"]["original_grading_available"] == 0
    assert historical["B"]["standalone_verification"] == 1
    assert transport.digest() == "817a30999410322faa1b44e6a4ec81842c00fb52dc4f88bbebcebe562b4f74a7"
    counts = load("counts.json")
    rows = load("scenarios.csv")
    index = {(r["variant"], r["arm"], r["scenario"]): r for r in rows}
    assert len(rows) == len(index) == 37
    long_dialogues(index)
    timing(index)
    for r in rows:
        sent, settled = int(r["mock_received"]), int(r["complete_receipts"])
        assert int(r["posts"]) >= sent == settled + int(r["pending"])
        assert settled == int(r["write_success"]) + int(r["write_lost"])
        assert int(r["executions"]) == int(r["points"]) <= int(r["write_success"])
        if r["scenario"] == "late":
            assert (sent, settled, r["write_lost"], r["executions"]) == (1, 1, "1", "0")
        if r["original_final_event"] == "1":
            assert sent == int(r["executions"]) + 1 == int(r["write_success"])
            assert r["pending"] == "0" and r["client_class"] == "NA"
    reasons = {
        "wrong": "response_model", "400": "upstream_http_400", "missing": "incomplete_stream",
        "partial": "JSONDecodeError", "incomplete": "invalid_tool", "duplicate": "upstream_reuse",
        "late_error": "incomplete_stream",
    }
    for name, reason in reasons.items():
        r = index["candidate", "B", name]
        assert r["upstream_reason"] == reason and r["client_class"] == "local_synthetic"
        assert int(r["executions"]) == int(name == "duplicate")
        assert r["pending"] == "1" and r["original_final_event"] == "0"

    def total(key):
        return sum(int(r[key]) for r in rows)

    primary = counts["primary"]
    assert total("mock_received") == primary["cli"] == 186
    assert total("pending") == counts["cli_matrix_intentionally_unresolved"] == 15
    assert total("original_final_event") == counts["cli_matrix_confirmed_finals"] == 11
    assert total("executions") == counts["cli_matrix_tools"] == 150
    assert boundaries() == primary["boundaries"]
    assert sum(primary.values()) == counts["primary_total"] == 225
    assert sum(primary.values()) + counts["diagnostic_total"] == counts["all_mock_total"] == 283
    assert total("real") == counts["real_new"] == counts["real_pending"] == 0
    assert counts["duplicate_upstream_decisions"] == counts["duplicate_executions"] == 0
    assert counts["false_successes"] == 0
    print("Phase 1.4C aggregates: 32 boundaries, 37 CLI scenarios, 6/6 long waits passed")
    print("225 primary + 58 diagnostic mock receptions, 0 new real requests, 0 new scored pairs")


if __name__ == "__main__":
    main()
