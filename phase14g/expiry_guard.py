"""Read-only terminal checks, called *after* transition.sealed's F checks.

anchor() is the sole writer. The trusted host calls it under its existing
publication lock after putting a numbered boundary and before releasing it.
No body, wire, command or caller-supplied path is used to infer host events.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time


class Invalid(ValueError):
    """Only constant, non-sensitive reason codes leave this module."""


def _check(condition, reason):
    if not condition:
        raise Invalid(reason)


def _stamp(t):
    _check(type(t) in (float, int) and math.isfinite(t) and t > 0, "expiry_clock")
    return t


def _digest(obj):
    return hashlib.sha256(_encode(obj)).hexdigest()


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _unique(pairs):
    values = dict(pairs)
    _check(len(values) == len(pairs), "expiry_duplicate_key")
    return values


def _parse(raw):
    row = json.loads(raw, object_pairs_hook=_unique)
    _check(type(row) is dict, "expiry_record")
    return row


def _exists(path):
    _check(not path.is_symlink(), "expiry_link")
    return path.exists()


def _read(path, *, optional=False):
    if not _exists(path) and optional:
        return None
    _check(path.is_file(), "expiry_missing")
    return _parse(path.read_bytes())


def _lines(path):
    if not _exists(path):
        return []
    _check(path.is_file(), "expiry_log")
    data = path.read_bytes()
    _check(data.endswith(b"\n"), "expiry_partial_log")
    return [_parse(line) for line in data.splitlines()]


def _tail(out, completed):
    # The F verifier has already read the prefix. Retain only the unfinished
    # command/result pair instead of another copy of all previous tool output.
    path = out / "private-tools.jsonl"
    if not _exists(path):
        _check(completed == 0, "expiry_trace")
        return []
    _check(path.is_file(), "expiry_trace")
    with path.open("rb") as stream:
        for _ in range(completed * 2):
            _check(stream.readline().endswith(b"\n"), "expiry_trace")
        rows = []
        for raw in stream:
            _check(len(rows) < 2 and raw.endswith(b"\n"), "expiry_trace")
            rows.append(_parse(raw))
    return rows


def _names(path):
    if not _exists(path):
        return set()
    _check(path.is_dir(), "expiry_directory")
    return {p.name for p in path.iterdir()}


def _index(n):
    _check(type(n) is int and n > 0, "expiry_index")
    return f"{n:06d}.json"


def anchor(out, b):
    """Write one durable, non-replaceable host observation of a committed point."""
    out = Path(out)
    clock = _read(out / "solve-clock.json")
    end = _stamp(clock["deadline_mono"])
    _check(clock.get("expiry_schema") == "g1", "expiry_schema")
    folder = out / "expiry-anchors"
    folder.mkdir(mode=0o700, exist_ok=True)
    _check(not folder.is_symlink() and not (out / "boundaries").is_symlink(), "expiry_link")
    name = _index(b["seq"])
    sha = _digest(b)
    _check(_digest(_read(out / "boundaries" / name)) == sha, "expiry_readback")
    observed = time.monotonic()
    _check(_stamp(b["commit_mono"]) <= observed < end, "expiry_late_commit")
    proof = dict(seq=b["seq"], tool=b["tool"], boundary_sha256=sha, mono=observed)
    with tempfile.NamedTemporaryFile(dir=folder) as staged:
        staged.write(_encode(proof))
        staged.flush()
        os.fsync(staged.fileno())
        _check(time.monotonic() < end, "expiry_late_anchor")
        os.link(staged.name, folder / name)
    for parent in (folder, out):
        fd = os.open(parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    _check(time.monotonic() < end, "expiry_late_anchor")


def _upstream(out, receipts, identity, start, deadline, stop, legacy, simulated):
    """Exactly one send per intent. A late durable receipt remains accounting evidence."""
    upstream = _lines(out / "upstream.jsonl")
    chain = ("send_start", "request_sent", "headers_received", "stream_end", "receipt_durable")
    _check(len(upstream) == len(chain) * len(receipts), "expiry_send_count")
    _check(not (out / "events").is_symlink(), "expiry_link")
    settled = {}
    prev = start
    for n, r in enumerate(receipts, 1):
        _check(type(r["seq"]) is int and r["seq"] == n and r["identity"] == identity and
               _stamp(r["deadline_mono"]) == deadline, "expiry_receipt")
        at = _stamp(r["intent_mono"])
        _check(prev <= at < stop, "expiry_intent")
        for j, event in enumerate(chain):
            e = upstream[(n - 1) * len(chain) + j]
            _check(e["event"] == event and type(e["seq"]) is int and e["seq"] == n and
                   at <= _stamp(e["mono"]) < stop, "expiry_send_order")
            if event == "headers_received":
                _check(e["status"] == 200, "expiry_headers")
            if event == "stream_end":
                _check(e["complete"] is True, "expiry_stream")
            at = e["mono"]
        _check(e["session_closed"] is False, "expiry_late_receipt")
        prev = settled[n] = at
    if simulated and not _exists(out / "http.jsonl"):
        return settled
    writes = set()
    last = start
    for row in _lines(out / "http.jsonl"):
        _check(row["event"] not in ("lost_delivery", "reconcile_only"), "expiry_lost_delivery")
        if row["event"] == "write":
            n = row["seq"]
            _check(type(n) is int and n in settled, "expiry_delivery")
            if not legacy or "mono" in row:
                t = _stamp(row["mono"])
                _check(max(last, settled[n]) <= t < stop, "expiry_late_write")
                if n not in writes and n < len(receipts):
                    _check(t <= receipts[n]["intent_mono"], "expiry_write_order")
                last = t
            writes.add(n)
    _check(writes == set(settled), "expiry_missing_delivery")
    return settled


def _admissions(out, simulated):
    """Group by host key without correcting event order or signal order."""
    events = {}
    if simulated and not _exists(out / "admission-tools.jsonl"):
        return None
    last = 0
    for row in _lines(out / "admission-tools.jsonl"):
        key = row["tool"]
        _check(last <= _stamp(row["mono"]), "expiry_admission_order")
        last = row["mono"]
        if row["event"] == "commit":
            _check(key not in events, "expiry_relaunch")
            events[key] = [row]
        else:
            _check(row["event"] == "reap" and key in events, "expiry_unbound_reap")
            events[key].append(row)
    return events


def _reap(events, reason, since, until):
    _check(events, "expiry_reap_missing")
    row = events.pop(0)
    begin = _stamp(row["begin_mono"])
    clear = _stamp(row["mono"])
    _check(row["reason"] == reason and row["empty"] is True and
           since <= begin <= clear <= until and row["grace_s"] == .7 and
           clear - begin <= _stamp(row["duration"]) and
           row["duration"] <= until - begin, "expiry_reap")
    signals = row["signals"]
    _check(set(signals) == {"TERM", "KILL"}, "expiry_signals")
    for sig, field in (("TERM", "term_mono"), ("KILL", "kill_mono")):
        count, t = signals[sig], row[field]
        _check(type(count) is int and count >= 0, "expiry_signal_count")
        if count:
            _check(begin <= _stamp(t) <= clear and t - begin < 4.4 and
                   (t - begin < .7) == (sig == "TERM"),
                   "expiry_signal_time")
        else:
            _check(t is None, "expiry_signal_unused")
    return row


def _tool_timeout(record, run, done, events, spawn, stop):
    proof = _read(record / "timeout.json", optional=True)
    if proof is None:
        _check(done is None or done["timeout_sha256"] is None, "expiry_timeout_missing")
        return spawn
    _check(proof["event"] == "tool_timeout" and proof["empty"] is True and
           all(_encode(proof[k]) == _encode(v) for k, v in run.items()), "expiry_timeout")
    fired = _stamp(proof["fired_mono"])
    clear = _stamp(proof["cleared_mono"])
    when = _stamp(proof["mono"])
    _check(run["deadline_mono"] == run["start_mono"] + run["limit_s"] and
           run["deadline_mono"] <= fired <= clear <= when < stop and
           spawn <= _stamp(proof["result_mono"]) <= clear, "expiry_timeout_clock")
    _check(events is not None, "expiry_timeout_evidence")
    reap = _reap(events, "tool_timeout", fired, when)
    _check(reap["mono"] == clear and all(_encode(reap[k]) == _encode(proof[k])
           for k in ("signals", "term_mono", "kill_mono")), "expiry_timeout_reap")
    if done is not None:
        _check(done["timeout_sha256"] == _digest(proof) and
               proof["returned_sha256"] == _digest(done["returned"]) and
               type(proof["exit"]) is int and proof["exit"] == done["returned"]["exit"],
               "expiry_timeout_digest")
    return when


def _cleanup(out, record, key, invalid, deadline, events, closed):
    reason = invalid["reason"]
    proof = _read(record / "cleanup.json")
    _check(proof["event"] == "group_cleanup" and proof["tool"] == key and
           proof["reason"] == reason and proof["status"] == "confirmed" and
           proof["failure"] is None, "expiry_cleanup_conflict")
    when = proof["mono"]
    _check(type(when) in (int, float) and math.isfinite(when), "expiry_cleanup_stale")
    _check(deadline <= invalid["mono"] <= when <= closed, "expiry_cleanup_stale")
    _stamp(proof["ts"])
    if events is not None:
        _reap(events, reason, invalid["mono"], when)
    for late in _lines(record / "late.jsonl"):
        _check(late["reason"] == reason and invalid["mono"] <= _stamp(late["mono"]) <= closed,
               "expiry_late_record")
    observations = [v for v in _lines(out / "tool-health.jsonl")
                    if v["event"] == "group_cleanup"]
    if observations:
        _check(len(observations) == 1 and all(observations[0][k] == proof[k] for k in
               ("event", "tool", "reason", "status", "failure", "mono")), "expiry_cleanup_health")
    return proof


def _point(out, n, key, run, point, earliest, stop, legacy, cleanup, trace):
    _check(type(point["seq"]) is int and point["seq"] == n and point["tool"] == key and
           point["decision"] == run["decision"] and point["progress"]["tool_key"] == key and
           point["progress"]["completed_tools"] == n, "expiry_point_identity")
    _check("time" in point, "expiry_time_missing")
    wall = _stamp(point["time"])
    if legacy:
        _check("commit_mono" not in point, "expiry_schema")
        if cleanup is not None:
            # F only: missing or contradictory wall records invalidate evidence.
            # This is never a conversion from wall time to the arm's monotonic clock.
            _check(len(trace) == 2 and
                   _stamp(run["started"]) <= _stamp(trace[0]["timestamp"]) <=
                   _stamp(trace[1]["timestamp"]) <= wall < cleanup["ts"], "expiry_point_late")
        return earliest
    obs = _read(out / "expiry-anchors" / _index(n))
    _check(type(obs["seq"]) is int and obs["seq"] == n and obs["tool"] == key and
           obs["boundary_sha256"] == _digest(point), "expiry_anchor_digest")
    _check(earliest <= _stamp(point["commit_mono"]) <= _stamp(obs["mono"]) < stop,
           "expiry_point_clock")
    return obs["mono"]


def _verify(out, receipts, timeout):
    _check(type(timeout) is bool and out.is_dir() and not out.is_symlink(), "expiry_input")
    cfg = _read(out / "start.json")
    identity = _digest(cfg)
    _check(type(cfg["fixture"]) is bool, "expiry_fixture")
    clock = _read(out / "solve-clock.json")
    legacy = "expiry_schema" not in clock
    _check(legacy or clock["expiry_schema"] == "g1", "expiry_schema")
    end = _stamp(clock["deadline_mono"])
    start = 0 if legacy and cfg["fixture"] and "start_mono" not in clock else _stamp(clock["start_mono"])
    _check(start < end and (start == 0 or start + 57600 == end or
           (cfg["fixture"] and end < start + 57600)), "expiry_arm_limit")
    simulated = legacy and cfg["fixture"] and start == 0
    client = _read(out / "client-exit.json", optional=simulated and not timeout)
    ended = _read(out / "client-ended.json", optional=True)
    closed = _read(out / "closed.json", optional=True)
    finish = _stamp(closed["mono"]) if closed is not None and (not legacy or "mono" in closed) else math.inf
    cutoff = end
    if client is not None:
        exit_at = _stamp(client["mono"])
        _check(type(client["code"]) is int and start <= exit_at <= finish and
               timeout == (exit_at >= end), "expiry_client_exit")
        cutoff = min(cutoff, exit_at)
    if ended is not None:
        _check(client is not None and type(ended["code"]) is int and ended["code"] == client["code"] and
               start <= _stamp(ended["mono"]) <= client["mono"] and
               timeout == (ended["mono"] >= end), "expiry_client_end")
        cutoff = min(cutoff, ended["mono"])
    invalid = _read(out / "invalid.json", optional=True)
    if invalid is not None:
        _check(timeout and invalid["source"] == "tool_lifecycle" and
               invalid["reason"] in ("deadline", "client_ended", "client_aborted",
                                     "client-ended.json", "client-exit.json", "client_cancelled") and
               end <= _stamp(invalid["mono"]) <= finish, "expiry_close_reason")
    _check(not _names(out / "queued") and not (out / "recovery").is_symlink() and
           not _exists(out / "recovery/pending.json"), "expiry_pending")
    settled = _upstream(out, receipts, identity, start, end, cutoff, legacy, simulated)
    admissions = _admissions(out, simulated)
    active = _read(out / "tool-active.json", optional=True)
    had_active = active is not None
    keys = [(r, k) for r in receipts for k in r["tools"]]
    present = _names(out / "tools")
    count = len(present)
    _check(len({k for r, k in keys}) == len(keys) and
           present == {k for r, k in keys[:count]} and
           all(re.fullmatch("[0-9a-f]{64}", k) for k in present), "expiry_tool_sequence")
    _check(count == len(keys) or (timeout and keys[count][0]["seq"] == len(receipts)),
           "expiry_unstarted")
    boundaries = _names(out / "boundaries")
    _check(len(boundaries) <= count and boundaries == {_index(i + 1) for i in range(len(boundaries))},
           "expiry_boundary_sequence")
    _check((not _exists(out / "expiry-anchors")) if legacy
           else _names(out / "expiry-anchors") == boundaries, "expiry_anchor_set")
    if admissions is not None:
        _check(list(admissions) == [k for r, k in keys[:count]], "expiry_admission_sequence")
    override = out / "f0-tool-limit.json"
    limit = 5400
    if _exists(override):
        limit = _read(override)["seconds"]
        _check(cfg["fixture"] and not override.stat().st_mode & 0o222 and
               type(limit) is int and 0 < limit <= 5400, "expiry_fixture_limit")
    last = start
    for n, (r, key) in enumerate(keys[:count], 1):
        record = out / "tools" / key
        _check(not record.is_symlink(), "expiry_link")
        run = _read(record / "running")
        _check(run["tool"] == key and run["identity"] == identity and
               type(run["seq"]) is int and run["seq"] == r["seq"] and
               run["decision"] == r["decision"] and run["command"] == r["commands"][key],
               "expiry_run_identity")
        begin = _stamp(run["start_mono"])
        queue = _stamp(run["queued_mono"])
        # F's synthetic saver backdates the queue by 20 ms, even on tmpfs.
        _check((settled[r["seq"]] <= queue or (simulated and queue == begin - .02)) and queue <= begin and
               max(last, settled[r["seq"]]) <= begin < cutoff, "expiry_queue")
        tool_end = min(end, begin + limit)
        _check(type(run["limit_s"]) is int and run["limit_s"] == limit and
               _stamp(run["arm_deadline_mono"]) == end and _stamp(run["deadline_mono"]) == tool_end,
               "expiry_tool_limit")
        events = admissions[key] if admissions is not None else None
        spawn = begin
        if events is not None:
            commit = events.pop(0)
            spawn = _stamp(commit["mono"])
            _check(begin <= spawn < min(tool_end, cutoff) and
                   all(_encode(commit[k]) == _encode(run[k]) for k in
                       ("deadline_mono", "arm_deadline_mono", "limit_s")), "expiry_start")
        done = _read(record / "completed", optional=True)
        since = _tool_timeout(record, run, done, events, spawn, cutoff)
        cleanup, tail = None, []
        if done is None:
            _check(timeout and invalid is not None and n == count and
                   r["seq"] == len(receipts) and _encode(active) == _encode(run),
                   "expiry_unreturned")
            cleanup = _cleanup(out, record, key, invalid, end, events, finish)
            active = None
            tail = _tail(out, n - 1)
            _check((n > len(boundaries) or len(tail) == 2) and (not tail or
                   (tail[0]["event"] == "start" and
                    hashlib.sha256(tail[0]["command"].encode()).hexdigest() == run["command"])) and
                   (len(tail) < 2 or tail[1]["event"] == "result"), "expiry_trace")
        else:
            _check(not _exists(record / "cleanup.json") and not _exists(record / "late.jsonl") and
                   n <= len(boundaries) and done["tool"] == key and done["detached"] is False,
                   "expiry_conflicting_completion")
        _check(not events, "expiry_extra_reap")
        if n <= len(boundaries):
            p = _read(out / "boundaries" / _index(n))
            since = _point(out, n, key, run, p, since, cutoff, legacy, cleanup, tail)
            if done is not None:
                last = _stamp(done["ack_mono"])
                _check(done["point"] == p["point"] and since <= last < cutoff, "expiry_ack")
                if r["seq"] < len(receipts):
                    _check(last <= receipts[r["seq"]]["intent_mono"], "expiry_result_order")
    _check(active is None, "expiry_orphan_active")
    if timeout and not had_active:
        _check(not _tail(out, count), "expiry_orphan_trace")


def verify(out, receipts, timeout):
    """Reject incomplete/contradictory terminal evidence with a bounded ValueError."""
    try:
        _verify(Path(out), receipts, timeout)
    except Invalid:
        raise
    except (KeyError, ValueError, TypeError, OSError, AttributeError, IndexError,
            OverflowError, RecursionError):
        raise Invalid("expiry_malformed") from None
