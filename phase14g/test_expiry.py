"""Synthetic deadline counterexamples with two separate verifiers."""
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from . import expiry_guard, recompute

RESULTS = []


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def put(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    if isinstance(obj, list):
        path.write_bytes(b"".join(encode(x) + b"\n" for x in obj))
    else:
        path.write_bytes(encode(obj))


def verdict(fn, *args):
    try:
        fn(*args)
    except ValueError as e:
        return str(e)
    return "pass"


def check(name, expected, args, old=None):
    cand, independent = [verdict(fn, *args) for fn in (expiry_guard.verify, recompute.audit)]
    RESULTS.append(dict(case=name, expected=expected, prior=old, guard=cand, audit=independent))
    if not ((cand == "pass") == (independent == "pass") == expected):
        raise AssertionError(f"{name} {expected=} {cand=} {independent=}")


KEY = "1" * 64
DIR = "tools/" + KEY
POINT = "boundaries/000001.json"
ANCHOR = "expiry-anchors/000001.json"
ACTIVE = "tool-active.json"
RUN = DIR + "/running"
ACK = DIR + "/completed"
CLEAN = DIR + "/cleanup.json"
UP = "upstream.jsonl"
AD = "admission-tools.jsonl"
HTTP = "http.jsonl"
CLOCK = "solve-clock.json"
END = 150
BEFORE = math.nextafter(END, -math.inf)
AFTER = math.nextafter(END, math.inf)


def virtual(*, completed=False, point=True, expired=True):
    start = dict(fixture=True)
    identity = sha256(encode(start)).hexdigest()
    clock = dict(start_mono=100, deadline_mono=END, expiry_schema="g1")
    run = dict(seq=1, identity=identity, tool=KEY, command=sha256(b"fixture").hexdigest(),
               decision="slot", queued_mono=102, start_mono=103,
               deadline_mono=END, arm_deadline_mono=END, limit_s=5400)
    r = dict(seq=1, identity=identity, deadline_mono=END, intent_mono=101, tools=[KEY],
             decision="slot", commands={KEY: run["command"]})
    chain = "send_start request_sent headers_received stream_end receipt_durable".split()
    net = [dict(event=x, mono=101.1 + j * .1, seq=1, session_closed=False)
           for j, x in enumerate(chain)]
    net[2]["status"] = 200
    net[3]["complete"] = True
    client = dict(code=-9 if expired else 0, mono=END if expired else 145)
    data = {"start.json": start, CLOCK: clock, "client-ended.json": client.copy(),
            "client-exit.json": client, "closed.json": dict(mono=155),
            HTTP: [dict(seq=1, mono=101.9, event="write")], UP: net,
            AD: [dict(event="commit", tool=KEY, mono=104, deadline_mono=END,
                      arm_deadline_mono=END, limit_s=5400)], RUN: run}
    if point:
        data[POINT] = dict(seq=1, tool=KEY, decision="slot", time=1000, commit_mono=105,
                           point="2" * 64, progress=dict(tool_key=KEY, completed_tools=1))
        data[ANCHOR] = dict(seq=1, tool=KEY, mono=106)
    if completed:
        data[ACK] = dict(tool=KEY, point="2" * 64, ack_mono=107, detached=False, timeout_sha256=None)
        data["private-tools.jsonl"] = [dict(event="start", command="fixture"), dict(event="result")]
    else:
        data[ACTIVE] = run.copy()
        data["invalid.json"] = dict(mono=END, source="tool_lifecycle", reason="deadline")
        data[CLEAN] = dict(event="group_cleanup", tool=KEY, status="confirmed", failure=None,
                           reason="deadline", mono=152, ts=1200)
        data[AD].append(dict(tool=KEY, event="reap", reason="deadline", empty=True,
                             begin_mono=150.1, mono=151.5, duration=1.41, grace_s=.7,
                             signals=dict(TERM=1, KILL=1), term_mono=150.2, kill_mono=151.1))
        data["private-tools.jsonl"] = [dict(event="start", command="fixture")]
        if point:
            data["private-tools.jsonl"].append(dict(event="result"))
    return data, [r]


def run_case(name, expected, mutate, *, expired=True, **options):
    data, rows = virtual(expired=expired, **options)
    mutate(data, rows)
    if ANCHOR in data and POINT in data:
        data[ANCHOR].setdefault("boundary_sha256", sha256(encode(data[POINT])).hexdigest())
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for path, value in data.items():
            put(root / path, value)
        check(name, expected, (root, rows, expired))


def change(path, **kwargs):
    return lambda d, r: d[path].update(kwargs)


def at(path, index, **kwargs):
    return lambda d, r: d[path][index].update(kwargs)


class Expiry(unittest.TestCase):
    def test_cutoff(self):
        # Each event is moved with dependent events, so equality is the only
        # failing order constraint. No implicit epsilon around the deadline.
        for label, when, expected in [("before", BEFORE, True), ("equal", END, False),
                                      ("after", AFTER, False)]:
            for field in ("intent", "receipt", "write", "queue", "spawn", "point", "anchor", "ack"):
                def shift(d, rows):
                    if field == "ack":
                        d[ACK]["ack_mono"] = when
                        return
                    if field == "intent":
                        rows[0]["intent_mono"] = when
                        for event in d[UP]:
                            event["mono"] = when
                    if field == "receipt":
                        d[UP][-1]["mono"] = when
                    if field in ("intent", "receipt", "write"):
                        d[HTTP][0]["mono"] = when
                    if field in ("intent", "receipt", "write", "queue"):
                        for k in (RUN, ACTIVE):
                            d[k].update(queued_mono=when, start_mono=when)
                    if field not in ("point", "anchor"):
                        d[AD][0]["mono"] = when
                    if field != "anchor":
                        d[POINT]["commit_mono"] = when
                    d[ANCHOR]["mono"] = when
                run_case(f"{field}_{label}", expected, shift, completed=field == "ack")
            def ending(data, rows):
                for file in ("client-ended.json", "client-exit.json"):
                    data[file]["mono"] = when
            run_case("exit_" + label, not expected, ending, completed=True)

    def test_controls(self):
        noop = lambda d, r: None
        run_case("normal", True, noop, expired=False, completed=True)
        run_case("delivered_before_expiry", True, noop, completed=True)
        run_case("committed_unreturned", True, noop)
        run_case("active_no_point", True, noop, point=False)
        run_case("wall_jump", True, change(POINT, time=999999999))
        run_case("term_only", True, at(AD, 1, kill_mono=None, signals=dict(TERM=1, KILL=0)))
        run_case("already_drained", True, at(AD, 1, term_mono=None, kill_mono=None,
                                             signals=dict(TERM=0, KILL=0)))

    def test_queue_and_recovery(self):
        def second(data, rows, *, begin=110, before_intent=False):
            key = "3" * 64
            first = rows[0]
            prefix = "tools/" + key
            first["tools"].append(key)
            first["commands"][key] = first["commands"][KEY]
            # The second socket was already queued during the first tool.
            data[prefix + "/running"] = dict(data[RUN], tool=key, queued_mono=103, start_mono=begin)
            data[AD].append(dict(data[AD][0], tool=key, mono=111))
            point = dict(data[POINT], seq=2, tool=key, point="4" * 64, commit_mono=112,
                         progress=dict(tool_key=key, completed_tools=2))
            data["boundaries/000002.json"] = point
            data["expiry-anchors/000002.json"] = dict(seq=2, tool=key, mono=113,
                    boundary_sha256=sha256(encode(point)).hexdigest())
            data[prefix + "/completed"] = dict(data[ACK], tool=key, point=point["point"], ack_mono=114)
            data["private-tools.jsonl"] *= 2
            rows.append(dict(first, seq=2, intent_mono=115 if not before_intent else 113,
                             tools=[], commands={}, decision="next"))
            data[UP] += [dict(x, seq=2, mono=116 + i) for i, x in enumerate(data[UP])]
            data[HTTP].append(dict(seq=2, mono=121, event="write"))

        run_case("two_queued", True, second, completed=True)
        run_case("overlap_execution", False, lambda d, r: second(d, r, begin=106), completed=True)
        run_case("intent_before_ack", False, lambda d, r: second(d, r, before_intent=True), completed=True)

        def queued(data, rows):
            rows[0]["tools"].append("3" * 64)
            rows[0]["commands"]["3" * 64] = rows[0]["commands"][KEY]
        run_case("no_start_for_queued_suffix", True, queued, completed=True)
        run_case("unstarted_normal_suffix", False, queued, completed=True, expired=False)

    def test_duration_cannot_round_down_to_the_witness(self):
        begin = 150.1
        upper = 152.0 - begin
        drift = math.nextafter(upper, math.inf)
        self.assertGreater(drift, upper)
        self.assertEqual(begin + drift, 152.0)
        run_case("duration_at_bound", True, at(AD, 1, duration=upper))
        run_case("duration_one_step", False, at(AD, 1, duration=drift))

    def test_damage(self):
        cases = {
            "queue_after_start": lambda d, r: [d[k].update(queued_mono=104) for k in (RUN, ACTIVE)],
            "queue_before_receipt": lambda d, r: [d[k].update(queued_mono=101) for k in (RUN, ACTIVE)],
            "queue_pending": change_of_file("queued/one", {}),
            "backup_overlap": change_of_file("recovery/pending.json", {}),
            "clock_drift": change(CLOCK, deadline_mono=151),
            "clock_downgrade": lambda d, r: d[CLOCK].pop("expiry_schema"),
            "clock_boolean": change(CLOCK, start_mono=True),
            "stale_close": change("closed.json", mono=151),
            "aborted_client": change("client-ended.json", mono=149),
            "early_cleanup": change(CLEAN, mono=149),
            "late_signal": at(AD, 1, term_mono=151.2),
            "early_kill": at(AD, 1, kill_mono=150.3),
            "invented_kill": at(AD, 1, signals=dict(TERM=1, KILL=0)),
            "unreaped": at(AD, 1, empty=False),
            "duration_after_seal": at(AD, 1, duration=60),
            "duration_after_witness": at(AD, 1, duration=2),
            "reap_missing": lambda d, r: d[AD].pop(),
            "cleanup_mismatch": change(CLEAN, reason="client_cancelled"),
            "cleanup_failure": change(CLEAN, failure="TimeoutError"),
            "cleanup_status": change(CLEAN, status="unresolved"),
            "orphan_active": change(ACTIVE, tool="fake"),
            "point_after_readback": change(POINT, commit_mono=107),
            "point_digest": change(ANCHOR, boundary_sha256="0" * 64),
            "point_missing_time": lambda d, r: d[POINT].pop("time"),
            "point_missing_anchor": lambda d, r: d.pop(ANCHOR),
            "cross_tool_admission": at(AD, 0, tool="fake"),
            "launch_extended": at(AD, 0, limit_s=5401),
            "duplicate_launch": lambda d, r: d[AD].insert(0, d[AD][0]),
            "duplicate_send": lambda d, r: d[UP].extend(d[UP]),
            "failed_headers": at(UP, 2, status=500),
            "incomplete_stream": at(UP, 3, complete=False),
            "health_conflict": lambda d, r: d.update({"tool-health.jsonl": [dict(d[CLEAN], mono=153)]}),
            "late_close": at(UP, -1, session_closed=True),
            "lost_delivery": at(HTTP, 0, event="lost_delivery"),
            "client_before_receipt": at(HTTP, 0, mono=101),
            "trace_orphan": lambda d, r: d["private-tools.jsonl"].append(dict(event="result")),
            "result_missing": lambda d, r: d["private-tools.jsonl"].pop(),
            "invalid_early": change("invalid.json", mono=149),
            "invalid_reason": change("invalid.json", reason="failed_outbound_binding"),
            "cleanup_missing": lambda d, r: d.pop(CLEAN),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                run_case(name, False, mutate)
        run_case("late_ack", False, change(ACK, ack_mono=146), completed=True, expired=False)
        run_case("ack_pre_boundary", False, change(ACK, ack_mono=105), completed=True)
        run_case("missing_point", False, lambda d, r: None, completed=True, point=False)
        run_case("extra_unbound_result", False,
                 lambda d, r: d["private-tools.jsonl"].append(dict(event="result")), completed=True)

    def test_anchor_publication(self):
        data, rows = virtual()
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for k, v in data.items():
                if k != ANCHOR:
                    put(out / k, v)
            with patch.object(expiry_guard.time, "monotonic", return_value=END):
                with self.assertRaises(ValueError):
                    expiry_guard.anchor(out, data[POINT])
            self.assertFalse((out / ANCHOR).exists())
            with patch.object(expiry_guard.time, "monotonic", side_effect=[106, END]):
                with self.assertRaises(ValueError):
                    expiry_guard.anchor(out, data[POINT])
            self.assertFalse((out / ANCHOR).exists())
            with patch.object(expiry_guard.time, "monotonic", return_value=106):
                expiry_guard.anchor(out, data[POINT])
                with self.assertRaises(FileExistsError):
                    expiry_guard.anchor(out, data[POINT])
            check("anchored", True, (out, rows, True))
            put(out / POINT, dict(data[POINT], time=1001))
            check("wall_rewrite", False, (out, rows, True))

def change_of_file(path, value):
    return lambda d, r: d.update({path: value})


if __name__ == "__main__":
    suite = unittest.main(exit=False)
    if not suite.result.wasSuccessful():
        raise SystemExit(1)
    print(json.dumps(dict(source="synthetic", count=len(RESULTS), cases=RESULTS), indent=2))
