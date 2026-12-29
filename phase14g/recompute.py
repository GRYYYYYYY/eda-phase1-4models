"""Offline expiry oracle. No imports from the gate or terminal verifier.

Consume the read-only receipt index, rebuild the tool timeline from host logs,
and report counters only. This is scoped to expiry, not the full F seal.
"""
from collections import deque
from hashlib import sha256
import json
import math
from pathlib import Path
import re


def require(ok):
    if not ok:
        raise ValueError("expiry_audit")


def digest(obj):
    raw = json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def obj(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def ordered(*values, before=math.inf):
    require(all(type(x) in (int, float) and math.isfinite(x) and 0 < x < before for x in values))
    require(all(a <= b for a, b in zip(values, values[1:])))


def check_timeout_return(root, n, proof, done):
    """Locate the outcome by ordinal independently of the timeout's offset."""
    path = root / "private-tools.jsonl"
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as src:
        for _ in range(2 * n - 1):
            require(src.readline().endswith(b"\n"))
        require(type(proof["trace_offset"]) is int and src.tell() == proof["trace_offset"])
        line = src.readline()
        require(line.endswith(b"\n"))
        row = json.loads(line, object_pairs_hook=obj)
    code = row["exit"]
    require(type(code) is type(proof["exit"]) is int and row["event"] == "result" and
            code == proof["exit"])
    suffix = (f'\n[Host] Tool timed out at its {proof["limit_s"]} s limit. '
              f'Process group confirmed empty. Observed exit {code}.\n')
    require(row["stderr"].endswith(suffix) and proof["stderr_suffix"] == suffix)
    prior = dict(exit=code, stdout=row["stdout"], stderr=row["stderr"].removesuffix(suffix))
    shown = dict(exit=code, stdout=row["stdout"][-60000:], stderr=row["stderr"][-60000:])
    require(proof["raw_sha256"] == digest(prior) and
            proof["returned_sha256"] == digest(shown) == digest(done["returned"]))


def _audit(root, receipts, timeout):
    def read(name):
        f = root / name
        require(f.is_file() and not f.is_symlink())
        return json.loads(f.read_bytes(), object_pairs_hook=obj)

    def stream(name):
        p = root / name
        require(not p.is_symlink())
        if not p.exists():
            return []
        require(p.is_file())
        data = p.read_bytes()
        require(data.endswith(b"\n"))
        return [json.loads(line, object_pairs_hook=obj) for line in data.splitlines()]

    def files(name):
        p = root / name
        require(not p.is_symlink())
        return {f.name for f in p.iterdir()} if p.exists() else set()

    cfg = read("start.json")
    clock = read("solve-clock.json")
    g = "expiry_schema" in clock
    require(not g or clock["expiry_schema"] == "g1")
    lab = not g and cfg["fixture"] is True and "start_mono" not in clock
    upper = clock["deadline_mono"]
    origin = 0 if lab else clock["start_mono"]
    ordered(upper)
    if not lab:
        ordered(origin, before=upper)
        require(upper == origin + 57600 or (cfg["fixture"] is True and upper < origin + 57600))
    limit = 5400
    override = root / "f0-tool-limit.json"
    if override.exists():
        limit = read(override)["seconds"]
        require(cfg["fixture"] is True and type(limit) is int and 0 < limit <= 5400 and
                not (override.stat().st_mode & 0o222))
    sealed_at = math.inf
    if (root / "closed.json").exists():
        closed = read("closed.json")
        if g or "mono" in closed:
            sealed_at = closed["mono"]
            ordered(sealed_at)
    live = upper
    require(type(timeout) is bool)
    if timeout or not lab or (root / "client-exit.json").exists():
        exit_row = read("client-exit.json")
        ended = read("client-ended.json") if (root / "client-ended.json").exists() else exit_row
        ordered(ended["mono"], exit_row["mono"])
        require(type(ended["code"]) is type(exit_row["code"]) is int and
                ended["code"] == exit_row["code"] and origin <= ended["mono"] and
                exit_row["mono"] <= sealed_at and
                (exit_row["mono"] >= upper) == timeout == (ended["mono"] >= upper))
        live = min(live, ended["mono"])
    invalid = read("invalid.json") if (root / "invalid.json").exists() else None
    if invalid is not None:
        ordered(upper, invalid["mono"])
        require(timeout and invalid["source"] == "tool_lifecycle" and
                invalid["mono"] <= sealed_at and invalid["reason"] in
                {"deadline", "client_ended", "client_aborted", "client-ended.json",
                 "client-exit.json", "client_cancelled"})
    require(not files("queued") and "pending.json" not in files("recovery"))
    http = stream("http.jsonl")
    writes = [x for x in http if x["event"] == "write"]
    require(not any(x["event"] in ("lost_delivery", "reconcile_only") for x in http))
    if not lab or http:
        require({x["seq"] for x in writes} == set(range(1, len(receipts) + 1)))
    net = stream("upstream.jsonl")
    require(len(net) == 5 * len(receipts))
    slots = []
    prior = origin
    for index, row in enumerate(receipts):
        seq = index + 1
        leg = net[5 * index:5 * seq]
        require([x["event"] for x in leg] ==
                "send_start request_sent headers_received stream_end receipt_durable".split())
        require(leg[2]["status"] == 200 and leg[3]["complete"] is True)
        require(all(type(x["seq"]) is int and x["seq"] == seq for x in leg + [row]))
        require(row["deadline_mono"] == upper and row["identity"] == digest(cfg) and
                leg[-1]["session_closed"] is False and prior <= row["intent_mono"])
        ordered(row["intent_mono"], *(x["mono"] for x in leg), before=live)
        prior = leg[-1]["mono"]
        delivered = [x for x in writes if x["seq"] == seq]
        for item in delivered:
            if g or "mono" in item:
                ordered(prior, item["mono"], before=live)
        if delivered and "mono" in delivered[0] and seq < len(receipts):
            ordered(delivered[0]["mono"], receipts[seq]["intent_mono"])
        slots.extend((row, key, prior) for key in row["tools"])
    require(len({k for r, k, t in slots}) == len(slots))
    names = files("tools")
    points = files("boundaries")
    anchors = files("expiry-anchors")
    require(anchors == (points if g else set()))
    require(names == {k for r, k, t in slots[:len(names)]})
    log = deque(stream("admission-tools.jsonl"))
    instrumented = not lab or bool(log)
    if log:
        ordered(*(event["mono"] for event in log))
    active = read("tool-active.json") if (root / "tool-active.json").exists() else None
    summary = dict(schema="g1" if g else "F", expired=timeout, sends=len(receipts),
                   writes=len(writes), tools=len(names), points=len(points),
                   completions=0, unreturned=0, tool_timeouts=0, reaped=0,
                   TERM=0, KILL=0, last_intent_mono=receipts[-1]["intent_mono"] if receipts else None)

    def collect(key, reason, low, high):
        event = log.popleft()
        require(event["tool"] == key and event["reason"] == reason and
                event["event"] == "reap" and event["empty"] is True and event["grace_s"] == .7)
        begin, clear = event["begin_mono"], event["mono"]
        ordered(low, begin, clear, high)
        ordered(event["duration"])
        # duration is sampled after clear and before the caller's witness.
        from fractions import Fraction
        end_sample = Fraction(begin) + Fraction(event["duration"])
        require(Fraction(clear) <= end_sample <= Fraction(high))
        require(event["duration"] >= clear - begin and set(event["signals"]) == {"TERM", "KILL"})
        for label, num in event["signals"].items():
            when = event[label.lower() + "_mono"]
            require(type(num) is int and num >= 0)
            if num == 0:
                require(when is None)
            else:
                ordered(begin, when, clear)
                require(when - begin < 4.4 and (label == "KILL") == (when - begin >= .7))
            summary[label] += num
        summary["reaped"] += 1
        return event

    previous = origin
    for n, (receipt, key, settled) in enumerate(slots, 1):
        seq = receipt["seq"]
        if key not in names:
            require(timeout and seq == len(receipts))
            continue
        require(re.fullmatch("[a-f0-9]{64}", key))
        folder = Path("tools") / key
        entries = files(folder)
        run = read(folder / "running")
        t = run["start_mono"]
        ordered(run["queued_mono"], t, before=live)
        require(t >= max(previous, settled) and
                (run["queued_mono"] >= settled or (lab and run["queued_mono"] == t - .02)))
        deadline = min(t + limit, upper)
        require(run["deadline_mono"] == deadline and run["arm_deadline_mono"] == upper and
                run["tool"] == key and run["command"] == receipt["commands"][key] and
                run["decision"] == receipt["decision"] and run["identity"] == digest(cfg) and
                type(run["seq"]) is int and run["seq"] == seq and
                type(run["limit_s"]) is int and run["limit_s"] == limit)
        if instrumented:
            admission = log.popleft()
            require(admission["tool"] == key and admission["event"] == "commit" and
                    admission["deadline_mono"] == deadline and admission["limit_s"] == limit and
                    admission["arm_deadline_mono"] == upper)
            ordered(t, admission["mono"], before=min(live, deadline))
            t = admission["mono"]
        timeout_digest = None
        if "timeout.json" in entries:
            event = read(folder / "timeout.json")
            require(event["event"] == "tool_timeout" and event["empty"] is True and
                    digest(run) == digest({k: event[k] for k in run}))
            ordered(t, event["result_mono"], event["cleared_mono"])
            ordered(deadline, event["fired_mono"], event["cleared_mono"], event["mono"], before=live)
            proof = collect(key, "tool_timeout", event["fired_mono"], event["mono"])
            require(proof["mono"] == event["cleared_mono"] and
                    all(event[k] == proof[k] for k in ("signals", "term_mono", "kill_mono")))
            t = event["mono"]
            timeout_digest = digest(event)
            summary["tool_timeouts"] += 1
        name = f"{n:06d}.json"
        p = None
        if name in points:
            points.remove(name)
            p = read("boundaries/" + name)
            require(type(p["seq"]) is int and p["seq"] == n == p["progress"]["completed_tools"]
                    and p["tool"] == key == p["progress"]["tool_key"] and p["decision"] == run["decision"])
            ordered(p["time"])
            if g:
                stamp = read("expiry-anchors/" + name)
                require(stamp["seq"] == n and stamp["tool"] == key and stamp["boundary_sha256"] == digest(p))
                ordered(t, p["commit_mono"], stamp["mono"], before=live)
                t = stamp["mono"]
            else:
                require("commit_mono" not in p)
        if "completed" in entries:
            done = read(folder / "completed")
            require("cleanup.json" not in entries and "late.jsonl" not in entries and p is not None and
                    done["point"] == p["point"] and done["tool"] == key and done["detached"] is False and
                    done["timeout_sha256"] == timeout_digest)
            if timeout_digest is not None:
                check_timeout_return(root, n, event, done)
            previous = done["ack_mono"]
            ordered(t, previous, before=live)
            if seq < len(receipts):
                ordered(previous, receipts[seq]["intent_mono"])
            summary["completions"] += 1
        else:
            require(timeout and n == len(names) and seq == len(receipts) and
                    invalid and digest(run) == digest(active))
            active = None
            c = read(folder / "cleanup.json")
            require(c["tool"] == key and c["reason"] == invalid["reason"] and
                    c["event"] == "group_cleanup" and c["status"] == "confirmed" and
                    c["failure"] is None and c["mono"] <= sealed_at)
            ordered(invalid["mono"], c["mono"])
            ordered(c["ts"])
            health = [x for x in stream("tool-health.jsonl") if x["event"] == "group_cleanup"]
            if health:
                require(len(health) == 1 and all(health[0][k] == c[k] for k in
                        ["event", "tool", "reason", "status", "failure", "mono"]))
            if instrumented:
                collect(key, c["reason"], invalid["mono"], c["mono"])
            for event in stream(folder / "late.jsonl"):
                ordered(invalid["mono"], event["mono"])
                require(event["reason"] == c["reason"] and event["mono"] <= sealed_at)
            trace = stream("private-tools.jsonl")
            tail = trace[2 * (n - 1):]
            require(2 * n - 2 <= len(trace) <= 2 * n)
            if tail:
                require(tail[0]["event"] == "start" and
                        sha256(tail[0]["command"].encode()).hexdigest() == run["command"])
            if len(tail) == 2:
                require(tail[1]["event"] == "result")
            if p:
                require(len(tail) == 2)
            if p and not g:
                ordered(run["started"], tail[0]["timestamp"], tail[1]["timestamp"],
                        p["time"], before=c["ts"])
            summary["unreturned"] += 1
    require(not points and not log and active is None)
    if timeout and not summary["unreturned"]:
        require(len(stream("private-tools.jsonl")) == 2 * len(names))
    return summary


def audit(out, receipts, timeout):
    """Return only derived counts and last intent. Reject inconsistent inputs."""
    try:
        return _audit(Path(out), receipts, timeout)
    except (OSError, TypeError, ValueError, AttributeError, IndexError, KeyError,
            OverflowError, RecursionError):
        raise ValueError("expiry_audit") from None
