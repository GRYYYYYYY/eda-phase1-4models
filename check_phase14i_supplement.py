"""Check the public Phase 1.4I supplement with Python 3.10+ and no network."""

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs" / "phase1_4i_supplement"
CODE = ROOT / "phase14i_supplement" / "code"


def table(name):
    with (DOCS / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def check_transport(streams):
    rows = table("transport.csv")
    groups = {name: {} for name in ("DIRECT", "MINIMAL_RELAY", "SESSION")}
    for row in rows:
        group = groups[row["route"]]
        case = row["case"]
        assert case not in group
        group[case] = row
        assert int(row["client_attempts"]) == int(row["mock_posts"]) + int(row["refused"])
        if row["upstream_flow"] != "NA":
            assert len(row["upstream_flow"].split(",")) == int(row["mock_posts"])

    direct, relay, sessions = (groups[k] for k in ("DIRECT", "MINIMAL_RELAY", "SESSION"))
    assert (len(direct), len(relay), len(sessions)) == (16, 10, 6)
    assert sum(int(x["mock_posts"]) for x in direct.values()) == 38
    assert sum(int(x["cli_events"]) for x in direct.values()) == 124
    assert direct["404"]["upstream_flow"] == "S404,N404"
    assert direct["404_once"]["upstream_flow"] == "S404,N200"
    assert direct["404_once"]["cli_success"] == "1"
    assert direct["400"]["mock_posts"] == "4"
    assert all(x["mcp_inherited_mock_upstream"] == "1" for x in direct.values())
    assert set(relay) == {"ok", "400", "404", "404_once", "429", "500", "503",
                          "first_byte", "broken_stream", "writeback"}
    for case, x in relay.items():
        assert x["mock_posts"] == "1" and x["mcp_inherited_mock_upstream"] == "0"
        assert int(x["receipts"]) == int(case in {"ok", "writeback"})
        assert int(x["cli_success"]) == int(case == "ok")
    assert relay["404"]["refused"] == "4"
    assert sessions["three_tools"]["mock_posts"] == direct["three_tools"]["mock_posts"] == "4"
    for case in ("compact", "compact_summary"):
        x = sessions[case]
        assert int(direct[case]["mock_posts"]) == 4 + int(direct[case]["summary_posts"])
        assert (x["mock_posts"], x["summary_posts"], x["refused"], x["cli_success"]) == ("3", "0", "4", "0")
    assert len(streams) == 3 and {x["case"] for x in streams} == {"clean", "cut", "abandon"}
    for x in streams:
        assert x["first_before_rest"] and x["received"] == 1 and x["attempts"] == 4
        assert x["receipts"] == int(x["case"] != "cut")
        if x["case"] == "clean":
            assert x["wire_equal"] and x["state"] == "terminal"
        else:
            assert x["state"] == "failed"


def check_trials(s):
    expected = {"normal": (9, 9), "expire": (1, 0), "preview": (2, 1)}
    assert s["trials"].keys() == expected.keys()
    for case, (posts, tools) in expected.items():
        row = s["trials"][case]
        assert row["attempts"] == row["receipts"] == row["mock_posts"] == posts
        assert row["telemetry_errors"] == posts and row["tool_returns"] == tools
        assert row["reconnected"] and row["runner_rc"] == 0 and row["seal_state"] == "complete"
        assert row["grading_status"] == "complete" and row["score_available"] is True
        assert row["total_score"] == 0 and row["task_passed"] is False
        if case == "expire":
            assert row["exception"] == "AgentTimeoutError" and row["seal_reason"] == "failed"
            assert row["end"] == "deadline" and row["limit"] == 25 and row["wall_ns"] >= 25 * 10**9
        else:
            assert row["exception"] is None and row["seal_reason"] == "finished"
            assert row["end"] == "complete" and row["wall_ns"] < row["limit"] * 10**9

    tools = table("tools.csv")
    assert [int(x["ordinal"]) for x in tools] == list(range(1, 10))
    assert int(tools[0]["exit"]) == s["official_exec"]["exit"] == 7
    assert s["official_exec"]["merged"] and tools[0]["status"] == "nonzero"
    assert float(tools[4]["elapsed_ms"]) >= 3250 and tools[4]["descendant_exits"] == "0"
    assert tools[6]["status"] == "unknown" and tools[6]["released"] == "1"
    assert tools[7]["status"] == "timeout" and tools[7]["cleanup_verified"] == "1"
    assert float(tools[7]["elapsed_ms"]) >= s["trials"]["normal"]["tool_limit"] * 1000
    assert tools[8]["status"] == "ok"
    assert [k for k, passed in s["initial_checks"].items() if not passed] == ["preview"]
    replay = s["preview_recheck"]
    assert tools[3]["preview"] == "1" and replay["newline"] and replay["length"] == 8040
    assert replay["delivered"] == s["preview_response_sha256"]


def main():
    if not __debug__:
        raise SystemExit("Please enable assertions")
    s = json.loads((DOCS / "summary.json").read_bytes())
    old = json.loads((DOCS.parent / "phase1_4i" / "summary.json").read_bytes())
    assert s["old_batch"] == old["verdict"] == "INVALID_PAIR"
    assert not old["original_judge_started"] and s["historical_grade"] == "NA"
    assert s["real_requests"] == s["real_evaluation_cost_cny"] == 0
    assert s["mode"] == "MINIMAL_RELAY" and s["direct"] == "BLOCKED"
    assert not s["live_validated"] and not s["automatic_compaction_continuation"]
    assert s["verdict"] == "READY_AWAITING_AUTH"
    assert (s["arm_s"], s["tool_s"], s["checkpoint_cap"]) == (57600, 5400, 12)
    assert s["limits"] == dict(cpus=16, memory_B=24 * 2**30, write_pool_B=30 * 2**30,
                               pids=4096, network="none", ipc="private", privileged=False,
                               has_host_binds=False)
    for folder, field, pattern in [(CODE, "source_sha256", "*.py"), (DOCS, "files", "*.csv")]:
        assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.glob(pattern)} == s[field], field
    check_transport(s["stream_tests"])
    check_trials(s)
    print("Phase 1.4I supplement OK. 3 offline judgments, 0 live requests. Original I INVALID_PAIR.")


if __name__ == "__main__":
    main()
