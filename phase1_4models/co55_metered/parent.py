"""Read-only check of one *closed* Phase 1.2 CO55 B exploration directory.

Run with python -B -m co55_metered.parent RUNTIME on Linux. Both copies
produced by co55_recovery.rescue must already exist. Does not open a VM,
run shell commands, read secrets, restore, send or authorize anything.
Compares one selected directory to the public milestone, not to other runs.
The private operator still verifies global lineage, FINAL_SHA256SUMS, tool
logs, temporary files, the independent review and the provider ledger.
"""
import argparse
import fcntl
import json
import math
from pathlib import Path
import re

from co55_recovery.checkpoint import LIMIT, digest, unpack

RUN = "p1v2-gcd-CO55-r1-B"
REQUESTED = "anthropic/claude-opus-5.5"
BASE = (222, 285)
LAST = (4, 4)
PROMPT = "435ece86213cbc08f2812e5dad7665041fb71da59018ea7522354062bb5018fb"
PIN = "f3bbecdc3f7805ac51711cc6afc59c52d3067754"


class Reject(Exception):
    """Only constant diagnostic codes may be returned to the caller."""


def check(ok, reason):
    if not ok:
        raise Reject(reason)


def count(value, positive=False):
    check(type(value) is int and value >= int(positive), "INVALID_COUNT")
    return value


def unique(pairs):
    row = dict(pairs)
    check(len(row) == len(pairs), "DUPLICATE_FIELD")
    return row


def path(p, directory=False):
    check(p.resolve(strict=True) == p and
          (p.is_dir() if directory else p.is_file()), "UNSAFE_PATH")
    return p


def read(p):
    return json.loads(path(p).read_bytes(), object_pairs_hook=unique)


def numbers(folder, prefix, n):
    paths = list(path(folder, True).glob(prefix + "-*.json"))
    check(len(paths) == n and {p.name for p in paths} ==
          {f"{prefix}-{i}.json" for i in range(1, n + 1)}, "SEQUENCE_GAP_OR_EXTRA")


def position(scope, review):
    prior = count(scope["previous_posts"]), count(scope["previous_tools"])
    segment = count(review["gateway_posts"], True), count(review["tool_events"], True)
    total = tuple(a + b for a, b in zip(prior, segment))
    if total == BASE:
        check(segment == LAST, "PUBLIC_SEGMENT_MISMATCH")
        state = "MATCHES_PUBLIC_COUNTS"
    elif all(a <= b for a, b in zip(total, BASE)):
        raise Reject("STALE_PARENT")
    else:
        check(all(a >= b for a, b in zip(prior, BASE)), "INCONSISTENT_LINEAGE")
        state = "PRIVATE_PROGRESS_AHEAD"
    times = scope["previous_agent_seconds"], review["agent_seconds"]
    check(all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in times),
          "INVALID_TIME")
    return dict(status=state, segment_posts=segment[0], segment_tools=segment[1],
                cumulative_posts=total[0], cumulative_tools=total[1],
                cumulative_agent_seconds=round(sum(times), 3))


def check_posts(attempt, posts, gate):
    # Paired host ledger records, followed by one local rejection without a POST.
    numbers(attempt, "post", posts)
    numbers(attempt, "response", posts + 1)
    denied = read(attempt / f"response-{posts+1}.json")
    check(count(denied["seq"]) == posts + 1 and denied["closed_reason"] == gate
          and "sent_at" not in denied and denied.get("forwarded", False) is False,
          "UNCERTAIN_LAST_SEND")
    bodies = []
    seen = set()
    for i in range(1, posts + 1):
        body = read(attempt / f"post-{i}.json")["body_sha256"]
        row = read(attempt / f"response-{i}.json")
        check(re.fullmatch("[a-f0-9]{64}", body) and body not in seen
              and row["body_sha256"] == body and count(row["seq"]) == i,
              "DUPLICATE_OR_CHANGED_POST")
        check(row["observed"] == REQUESTED and row["status"] == 200
              and row["stream_complete"] is True and not row.get("stream_error")
              and count(row["booked_micro"], True) == row["estimate_high_micro"],
              "UNRESOLVED_RESPONSE")
        seen.add(body)
        bodies.append(body)
    return bodies


def check_boundaries(vm, attempt_id, tools, bodies):
    numbers(vm, "boundary", tools)
    previous = 0
    for i in range(1, tools + 1):
        row = read(vm / f"boundary-{i}.json")
        n = count(row["completed_requests"], True)
        check(row["attempt"] == attempt_id and row["fixture"] is False
              and count(row["tool"]) == i and count(row["in_flight"]) == 0
              and previous <= n <= len(bodies) and row["latest_body"] == bodies[n-1],
              "BOUNDARY_MISMATCH")
        previous = n
    check(previous == len(bodies) and row["point"], "CHECKPOINT_BEHIND_LEDGER")
    return row


def check_export(root, start, boundary):
    index = read(root / "extracted/index.json")
    check(index == read(root / "from-disk/index.json") and index["boundary"] == boundary
          and index["point"] == boundary["point"] and index["allow_post"] is False
          and index["requires_fresh_ledger_reconciliation"] is True, "EXPORT_INDEX_MISMATCH")
    identity = index["identity"]
    fields = ("attempt", "run_id", "route", "canonical_model", "input_sha256", "commit", "effort")
    check(all(identity[k] == start[k] for k in fields)
          and identity["context"] == read(root / "calibration.json")["context"]
          and identity["image"], "CHECKPOINT_IDENTITY_MISMATCH")
    a = path(root / "extracted/work.point")
    b = path(root / "from-disk/work.point")
    check(0 < a.stat().st_size == b.stat().st_size <= 2 * LIMIT, "EXPORT_SIZE")
    raw = a.read_bytes()
    check(raw == b.read_bytes(), "EXPORT_MISMATCH")
    progress, files = unpack(raw, identity, index["point"])
    check(count(progress["completed_tools"]) == boundary["tool"]
          and progress["native_session"] is False and "constraint.sdc" in files
          and {k: digest(v) for k, v in files.items()} == index["members"],
          "CHECKPOINT_CONTENT_MISMATCH")
    return len(files)


def inspect_locked(root):
    vm = path(root / "B", True)
    scope, review = read(root / "scope.json"), read(vm / "review.json")
    check(scope["official"] is False and scope["slots"] == [RUN]
          and scope["route"] == "CO55", "WRONG_SCOPE")
    report = position(scope, review)
    gate = review["gate_closed"]
    check(review["sealed"] is True and read(root / "independent.json")["verified"] is True,
          "NOT_SEALED_OR_UNVERIFIED")
    check(gate in ("pair_budget", "request_cap", "slot_budget", "input_cap")
          and review["declined"]["forwarded"] is False, "NOT_LOCAL_REFUSAL")
    budget = read(vm / "budget.json")
    check(all(type(budget[key]) is int and budget[key] == 0 for key in
              ("pending_requests", "inflight_micro", "slot_inflight_micro"))
          and budget["final_meter_observed"] is True, "UNRESOLVED_METER")
    binding = read(vm / "binding.json")
    attempt_id, start = binding["attempt"], binding["start"]
    check(binding["mode"] == "B" and re.fullmatch(RUN + "-[a-f0-9]{12}", attempt_id)
          and start["attempt"] == attempt_id and start["run_id"] == RUN
          and start["official"] is False and start["route"] == "CO55"
          and start["channel"] == "ssy" and start["requested"] == REQUESTED
          and start["canonical_model"] == "claude-opus-5-5" and start["effort"] == "high"
          and start["commit"] == PIN and start["input_sha256"] == PROMPT, "WRONG_BINDING")
    attempts = path(root / "attempts", True)
    attempt = path(attempts / attempt_id, True)
    check([p for p in attempts.iterdir() if p.is_dir()] == [attempt], "MULTIPLE_ATTEMPTS")
    check(read(attempt / "start.json") == start, "START_MISMATCH")
    bodies = check_posts(attempt, report["segment_posts"], gate)
    last = check_boundaries(vm, attempt_id, report["segment_tools"], bodies)
    report["workspace_files"] = check_export(root, start, last)
    return report


def inspect_parent(runtime):
    """Return only sanitized checks. No successful status permits a new request."""
    response = dict(allow_post=False, official_resume=False,
                    global_latest_verified=False, full_manifest_verified=False,
                    temporary_files_verified=False, platform_billing_verified=False)
    try:
        root = path(Path(runtime).absolute(), True)
        with path(root / "active.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            response.update(inspect_locked(root))
    except BlockingIOError:
        response["status"] = "ACTIVE_OR_LOCKED"
    except Reject as exc:
        response["status"] = str(exc)
    except FileNotFoundError:
        response["status"] = "MISSING_EVIDENCE"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
        response["status"] = "INVALID_EVIDENCE"
    return response


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    result = inspect_parent(parser.parse_args(argv).runtime)
    print(json.dumps(result, sort_keys=True))
    return {"MATCHES_PUBLIC_COUNTS": 0, "PRIVATE_PROGRESS_AHEAD": 3}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
