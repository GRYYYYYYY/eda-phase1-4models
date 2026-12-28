"""Phase 1.4E. Read host evidence only. Never derive a result from the candidate body."""

import fcntl
import hashlib
import json
import math
import re
import time
from contextlib import contextmanager

from .contract import bind, check, enc, h, put, read
from phase14c import transport as tx

VERSION = "phase14e-host-v1"


@contextmanager
def session_lock(out):
    with (out / ".phase14e.lock").open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        yield


def scope(book):
    return dict(
        batch=book.start["batch"],
        arm=book.start["arm"],
        attempt=book.start["attempt"],
        session=book.ident,
    )


def invalidate(book, body):
    """Caller holds session_lock. A later tool completion cannot reopen this session."""
    book.blocked = True
    marker = book.out / "invalid.json"
    if not marker.exists():
        put(
            marker,
            dict(
                **scope(book),
                reason="failed_outbound_binding",
                seq=len(book.prev) + 1,
                body_sha256=h(body),
                epoch=time.time(),
                mono=time.monotonic(),
            ),
        )


def active(book):
    """Must run under the same flock as queue admission, start, commit and seal."""
    out = book.out
    check(
        not book.blocked
        and not tx.closed(out)
        and not (out / "invalid.json").exists()
        and not (out / "relay-stop.json").exists(),
        "sealed_session",
    )
    check(
        bind(read(out / "start.json")) == book.ident == bind(book.start)
        and out.name == book.start["attempt"]
        and read(book.d / "identity") == dict(key=book.ident),
        "wrong_journal",
    )
    queue = out / "queued"
    check(
        not queue.is_symlink() and (not queue.exists() or not any(queue.iterdir())),
        "queued",
    )
    check(not (out / "tool-active.json").exists(), "tool_running")
    deadline = read(out / "solve-clock.json")["deadline_mono"]
    check(
        type(deadline) in (float, int)
        and math.isfinite(deadline)
        and time.monotonic() < deadline,
        "deadline",
    )
    return deadline


def tool_returns(turns, records):
    """Extract actual, ordered results. Previously committed returns are immutable."""
    current = []
    for i, row in enumerate(records):
        prev, now = turns[2 * i + 1 : 2 * i + 3]
        check(
            set(now) == {"role", "content"}
            and isinstance(now["content"], list)
            and isinstance(prev["content"], list)
            and all(b["type"] != "tool_result" for b in prev["content"]),
            "tool_turn",
        )
        calls = [b for b in prev["content"] if b["type"] == "tool_use"]
        keys = row["tools"]
        check(
            row["stop_reason"] == "tool_use"
            and keys
            and len(calls) == len(keys) == len(now["content"]),
            "tool_count",
        )
        current = []
        for call, block, key in zip(calls, now["content"], keys, strict=True):
            check(
                call["name"] == "mcp__eda__run"
                and set(call["input"]) == {"command"}
                and h(call["id"].encode()) == key
                and h(call["input"]["command"].encode()) == row["commands"][key]
                and block["type"] == "tool_result"
                and block["tool_use_id"] == call["id"],
                "tool_link",
            )
            # The CLI can move an ephemeral cache breakpoint as history grows.
            check(
                set(block)
                <= {"type", "tool_use_id", "content", "is_error", "cache_control"}
                and type(block.get("is_error", False)) is bool,
                "tool_schema",
            )
            if "cache_control" in block:
                cache = block["cache_control"]
                check(
                    cache["type"] == "ephemeral"
                    and set(cache) <= {"type", "ttl"}
                    and cache.get("ttl", "5m") in ("5m", "1h"),
                    "cache_control",
                )
            content = block["content"]
            check(isinstance(content, (str, list)), "tool_content")
            current.append(
                dict(
                    tool=key, error=block.get("is_error", False), result=h(enc(content))
                )
            )
        if i + 1 < len(records):
            check(current == records[i + 1]["results"], "changed_tool_history")
    return current


def regular(path):
    check(path.is_file() and not path.is_symlink(), "missing_host_file")
    return path


def digest_file(path):
    digest = hashlib.sha256()
    with regular(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def visible_result(source):
    """Host execute() returns the last 60000 characters of each stream, in this order."""
    code = source["exit"]
    check(
        type(code) is int
        and isinstance(source["stdout"], str)
        and isinstance(source["stderr"], str),
        "bad_exit",
    )
    check(
        not (
            code in (124, 125) and source["stderr"].startswith("Execution exception: ")
        ),
        "unknown_process_outcome",
    )
    return dict(
        exit=code, stdout=source["stdout"][-60000:], stderr=source["stderr"][-60000:]
    )


def rendered(record, visible, run, point):
    """Only a host-captured preview can replace the normal MCP text array.

    preview.json and preview.raw are write-once host artifacts independent of
    the POST. The reference is compared as data, never opened as a pathname.
    Without both artifacts a preview string can never match.
    """
    path = record / "preview.json"
    if not path.exists():
        check(not (record / "preview.raw").exists(), "incomplete_preview")
        return [dict(type="text", text=visible)], None
    proof = read(path)
    ref = proof["reference"]
    check(
        all(proof[k] == run[k] for k in ("identity", "tool", "seq", "decision"))
        and proof["point"] == point
        and proof["sha256"] == h(visible.encode())
        and digest_file(record / "preview.raw") == proof["sha256"],
        "preview_source",
    )
    match = re.fullmatch(
        r"/home/client/\.claude/projects/[-\w]+/[-\w]+/tool-results/([-\w]+)\.txt", ref
    )
    check(match and h(match[1].encode()) == run["tool"], "preview_reference")
    length = proof["prefix_chars"]
    check(type(length) is int and 0 < length < len(visible), "preview_size")
    # This is a pinned format, not a substring search. Unknown renderings fail closed.
    size, label = proof["size_label"], proof["preview_label"]
    check(
        all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[ ]?[KMG]?B", s) for s in (size, label)),
        "preview_label",
    )
    text = (
        f"<persisted-output>\nOutput too large ({size}). Full output saved to: {ref}\n\n"
        f"Preview (first {label}):\n{visible[:length]}\n...\n</persisted-output>"
    )
    check(h(text.encode()) == proof["rendered_sha256"], "preview_digest")
    return text, h(enc(proof))


def _verify_tool(book, prior, key, ordinal, command, result, trace_sha, limit):
    out = book.out
    record = out / "tools" / key
    check(not record.is_symlink(), "linked_tool")
    run = read(record / "running")
    check(
        run["tool"] == key
        and run["identity"] == book.ident
        and run["seq"] == prior["seq"]
        and run["decision"] == prior["decision"]
        and run["command"] == prior["commands"][key] == h(command["command"].encode()),
        "tool_identity",
    )
    check((record / "completed").is_file(), "tool_incomplete")
    done = read(record / "completed")
    point = done["point"]
    check(
        re.fullmatch("[0-9a-f]{64}", point)
        and done["tool"] == key
        and done["detached"] is False,
        "tool_completion",
    )
    boundary = read(out / "boundaries" / f"{ordinal:06d}.json")
    ident = boundary["identity"]
    fields = (
        "run_id",
        "route",
        "attempt",
        "input_sha256",
        "canonical_model",
        "effort",
        "commit",
    )
    check(
        all(ident[k] == book.start[k] for k in fields)
        and ident["image"]
        and ident["context"]
        and boundary["seq"] == ordinal
        and boundary["tool"] == key
        and boundary["decision"] == run["decision"]
        and boundary["point"] == point
        and isinstance(boundary["members"], dict)
        and boundary["skipped"] == [],
        "wrong_boundary",
    )
    progress = boundary["progress"]
    outcome = progress["outcome"]
    returned = visible_result(result)
    check(
        command["event"] == "start"
        and result["event"] == "result"
        and progress.get("tool_key", key) == key
        and progress["tools_sha256"] == trace_sha
        and outcome["command_hash"] == run["command"]
        and outcome["result_hash"]
        == h((result["stderr"] + "\n" + result["stdout"]).encode())
        and type(outcome["exit"]) is int
        and outcome["exit"] == returned["exit"]
        and enc(done["returned"]) == enc(returned),
        "wrong_result",
    )
    order = (
        prior["finished_at"],
        run["started"],
        command["timestamp"],
        result["timestamp"],
        boundary["time"],
        done["ack"],
        limit,
    )
    check(
        all(type(t) in (float, int) and math.isfinite(t) and t > 0 for t in order)
        and list(order) == sorted(order),
        "late_workpoint",
    )
    visible = json.dumps(returned, ensure_ascii=False)
    content, preview = rendered(record, visible, run, point)
    # A nonzero command exit is ordinary MCP content. is_error is a transport error.
    expected = dict(tool=key, error=False, result=h(enc(content)))
    proof = dict(
        **expected,
        ordinal=ordinal,
        seq=run["seq"],
        decision=run["decision"],
        state="completed",
        exit=returned["exit"],
        point=point,
        ended_epoch=result["timestamp"],
        backup_epoch=boundary["time"],
        ack_epoch=done["ack"],
        trace_sha256=trace_sha,
        boundary_sha256=h(enc(boundary)),
        completion_sha256=h(enc(done)),
        visible_sha256=h(visible.encode()),
        preview_sha256=preview,
    )
    return expected, proof, boundary


def evidence(book, results, *, sent_at=None):
    """Validate each transition on disk. Earlier .point files can rotate out.

    Wire.exchange has verified the point, members and tools trace before publishing
    each boundary. On the live path verify the current point itself as well.
    Recovery rechecks the retained manifests against the proof in each intent.
    """
    if not book.prev:
        check(not results, "unexpected_results")
        return []
    if sent_at is None:
        from .preview import capture

        capture(book)
    prior = book.prev[-1]
    check(
        read(book.file(prior["seq"], "receipt")) == prior
        and prior["identity"] == book.ident,
        "changed_receipt",
    )
    check(len(results) == len(prior["tools"]) > 0, "closed")
    offset = sum(len(row["tools"]) for row in book.prev[:-1])
    trace = hashlib.sha256()
    proofs = []
    limit = sent_at if sent_at is not None else time.time()
    with regular(book.out / "private-tools.jsonl").open("rb") as stream:
        for _ in range(offset * 2):
            trace.update(stream.readline())
        for ordinal, (key, observed) in enumerate(
            zip(prior["tools"], results, strict=True), offset + 1
        ):
            start, result = stream.readline(), stream.readline()
            check(start.endswith(b"\n") and result.endswith(b"\n"), "missing_tool_exit")
            trace.update(start)
            trace.update(result)
            expected, proof, boundary = _verify_tool(
                book,
                prior,
                key,
                ordinal,
                json.loads(start),
                json.loads(result),
                trace.hexdigest(),
                limit,
            )
            check(observed == expected, "visible_result_mismatch")
            proofs.append(proof)
        if sent_at is None:
            check(not stream.read(1), "unbound_tool")
            recovery = book.out / "recovery"
            note = read(recovery / "latest.json")
            check(
                all(note[k] == boundary[k] for k in ("identity", "progress", "point"))
                and digest_file(recovery / (note["point"] + ".point")) == note["point"],
                "uncommitted_workpoint",
            )
    return proofs
