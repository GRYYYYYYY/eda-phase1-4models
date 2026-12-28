"""Check the public Phase 1.4E records using Python 3.10+ and no external services."""

import csv
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path

import check_phase14d

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "docs/phase1_4e"
DIGEST = {
    "attempts.csv": "df2ee5f96a459bc9c7c7e4436a5b229f73389cfc162ade667ca185db44150781",
    "cli.csv": "e41b7ee08a23f09f9bc0404bca018392d052d6b306df74c562f775e6841d15c4",
    "review.csv": "5b1573841d9a5008fa261c8dd232a928b56b0bb34ba22c2444c0213311bf3bb4",
    "summary.json": "3cd3f1ff44890b8e953764d75a88f67a31e5aaea0fec7b37db3bbaac8ccea351",
}


def load(name):
    data = (DATA / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == DIGEST[name], name
    if name.endswith(".csv"):
        return list(csv.DictReader(data.decode().splitlines()))
    return json.loads(data, parse_float=D)


def check_history(history):
    old = check_phase14d.load("summary.json")
    first, last = old["mcp"]
    assert old["verdict"]["status"] == "INVALID_PAIR"
    assert first["next_decision"] == history["earliest_reject"] == 137
    assert first["point_after_next_intent_s"] > first["return_after_next_intent_s"] > 0
    assert history["strict_isolated_rejects"] == [137, 151, 247]
    assert last["decision"] == 246 and last["next_decision"] == 247
    assert last["wrapper_code"] == 125 and history["simulation_exit"] is None
    assert (
        last["point_after_next_intent_s"] is None
        and history["last_complete_seq"] == 245
    )
    t = history["relative_s"]
    (end,) = t["wrapper"]
    assert end == D(str(last["return_after_next_intent_s"]))
    # Each relative timestamp was independently rounded to microseconds.
    idle = t["client_timeout"][0] - t["tool246_mcp"][0]
    assert abs(idle - D(str(last["idle_to_error_post_s"]))) <= D("0.000001")
    elapsed = end - t["tool246_mcp"][0]
    assert elapsed - D(history["running_to_start"]) == D(history["start_to_wrapper"])
    assert 0 < D(history["intent_to_response_finished_at"]) < t["gateway"][0] < 8
    assert t["gateway"][0] < t["operator"][0] < t["client"][-1] < t["bridge"][0] < end
    assert end - t["client"][-1] == D("42107.933105")
    backups = t["backup_attempts"]
    assert len(backups) == old["backup_failures"] == 6 and backups == sorted(backups)
    assert end < backups[0] < t["harbor"][0] < backups[1]
    assert history["backup_classes"] == ["RuntimeError"] * 6
    assert 0 < end < history["tool_sum"] < history["wall_report"]
    cpu, observed = D(history["cpu_s"]), D(history["sampled_wall_s"])
    assert observed <= end and D("0.99") < cpu / observed < D("1.01")
    print(
        f"Historical first rejection {first['next_decision']}, 246 tail {end}s ({100 * end / history['wall_report']:.3f}% of wall, already in tool time)"
    )


def check_attempts(rows):
    fields = (
        "receives refused intents mock confirmed visible tools points final".split()
    )
    assert len(rows) == 12
    for row in rows:
        counts = {k: int(row[k]) for k in fields}
        assert all(n >= 0 for n in counts.values())
        assert (
            counts["receives"] - counts["refused"]
            == counts["intents"]
            == counts["mock"]
            == counts["confirmed"]
        )
        assert counts["tools"] + counts["final"] == counts["confirmed"]
        assert (
            counts["points"]
            == counts["visible"]
            == counts["tools"] - (row["profile"] == "abort")
        )
        assert row["duplicate"] == row["pending"] == row["provider_posts"] == "0"
        if row["profile"] == "short":
            assert row["exits"] == "0/7/0" and counts["final"] == 1
        if row["profile"] == "abort":
            assert (
                row["exits"] == "NA"
                and counts["intents"] == 1
                and counts["refused"] >= 1
            )
    final = [r for r in rows if r["round"] == "R2"]
    assert [r["profile"] + r["arm"] for r in final] == [
        "abortA",
        "shortA",
        "shortB",
        "longA",
    ]
    for sample, expected in [
        (rows, [42, 9, 33, 33, 33, 21, 24, 21, 9]),
        (final, [13, 2, 11, 11, 11, 7, 8, 7, 3]),
    ]:
        assert [sum(int(r[k]) for r in sample) for k in fields] == expected
    assert [r["exits"] for r in rows if r["profile"] == "long"] == ["127", "0", "0"]
    print("12 integrated attempts, 33 loopback receipts, no provider traffic")


def check_controls(s, cli):
    assert len(cli) == 12
    tests = {(row["group"], row["case"]): row for row in cli}
    assert tests["matrix2", "silent"]["correct"] == "True"
    hard = tests["matrix2", "hard"]
    assert (
        hard["timeout"] == "True"
        and hard["idle"] == "False"
        and int(hard["notifications"]) > 0
    )
    for mode in ("silent", "missing", "wrong"):
        case = tests["matrix3", mode]
        assert case["idle"] == "True" and 59 < float(case["next_request_s"]) < 61
    ok = tests["matrix3", "progress"]
    assert (
        ok["correct"] == "True"
        and float(ok["next_request_s"]) >= 72
        and int(ok["notifications"]) > 60
    )
    assert tests["matrix4", "stopped"]["idle"] == "True"
    for tag in ["R1", "R2"]:
        tool = s["long"][tag]
        assert 1800 < tool["last_s"] < tool["tool_s"] <= 1920
        assert (
            tool["tool_s"] >= 1870
            and tool["backup_s"] > 0
            and tool["notifications"] == 62
        )
        assert tool["exit"] == 0 and tool["visible"] == 1 and tool["next_bytes"] > 0
        test = s["simulation"][tag]
        assert 60 <= test["wall_s"] <= 120 and test["falling_edges"] == 35000000
        assert (
            test["state"] == "000000"
            and test["operations"] == test["ready"] == 0
            and test["valid"] == 1
        )
        positive = s["calibration"][tag]["oracle"]
        assert positive["final_qualified"] and positive["history"] == positive["Q"] == 1
        assert 0 < positive["first_cpu_ns"] < positive["cpu_ns"]
        otq = 1 - D(positive["first_cpu_ns"]) / positive["cpu_ns"]
        assert round(otq, 4) == positive["OTQ"] > 0
        empty = s["calibration"][tag]["noop"]
        assert (
            empty["Q"] == empty["OTQ"] == empty["history"] == 0
            and empty["first_cpu_ns"] is None
        )
        print(
            f"{tag} original idle setting, tool {tool['tool_s']}s, calibration OTQ {otq:.4f} / 0"
        )
    for arm in "AB":
        trial = s["short"][arm]
        assert 3000000 < trial["bytes_max"] <= 4194304 and trial["delay"] >= 18
        assert trial["heartbeat"] >= 1 and trial["previews"] == 1
    abort = s["abort"]
    assert abort["progress"] >= 2 and abort["last_tick"] < abort["cancel_elapsed"] < 66
    assert 0 < abort["invalid_to_reap"] < 5 and abort["signals"]["KILL"] > 0


def check_review(s, rows):
    assert s["review"]["R1"]["verdict"] == "BLOCKED"
    assert s["review"]["R2"]["verdict"] == "OFFLINE_RECORDS_COMPLETE"
    cases = {r["case"]: r for r in rows}
    assert len(cases) == len(rows) == 38
    for name in ["active_timeout", "active_queued_timeout", "r1_original", "r1_sid"]:
        case = cases[name]
        assert (
            case["count"] == case["meter"] == "0"
            and case["restart"] == "sealed_session"
        )
    assert {name for name, row in cases.items() if row["count"] == "1"} == {
        "nonzero",
        "preview",
        "r1_first",
        "new_first_session",
        "changed_assistant_text",
        "changed_old_assistant",
        "changed_schema",
        "changed_system",
    }
    assert all((r["new_intent"] == "True") == bool(int(r["count"])) for r in rows)
    assert cases["same_retry"]["outcome"] == "cache"
    print(
        "R1 blocked, R2 rechecked. First authenticated input and non-tool text remain trust boundaries."
    )


def main():
    check_phase14d.main()
    s = load("summary.json")
    assert (
        hashlib.sha256((ROOT / "phase14e/relay.py").read_bytes()).hexdigest()
        == s["relay_sha256"]
    )
    assert s["new_provider_requests"] == s["evaluation_CNY"] == s["valid_pairs"] == 0
    assert not s["training"] and s["codex_usage"] is None
    check_history(s["history"])
    check_attempts(load("attempts.csv"))
    check_controls(s, load("cli.csv"))
    check_review(s, load("review.csv"))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    main()
