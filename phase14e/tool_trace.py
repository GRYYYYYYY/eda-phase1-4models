"""Host-only observation. No observations enter the user's command or reply."""

import asyncio
import time
import re
import os
import stat
import hashlib
import tempfile
from .contract import append, put, read, check, h, enc, bind
from .work_checkpoint import atomic
from .phase14e_lifecycle import Stopped, exists, fence, remaining


def pin(out, command):
    mark = out / "events"
    ident = bind(read(out / "start.json"))
    for intent in mark.glob("*.post"):
        check(intent.with_suffix(".receipt").is_file(), "unresolved_intent")
    f = max(mark.glob("*.receipt"))
    digest = h(command.encode())
    receipt = read(f)
    check(receipt["identity"] == ident, "tool_identity")
    check(f.name == "%06d.receipt" % receipt["seq"], "tool_sequence")
    ids = [v for v in receipt["tools"] if receipt["commands"][v] == digest]
    check(ids, "not_requested")
    root = out / "tools"
    root.mkdir(exist_ok=True, mode=0o700)
    for key in ids:
        # Sequential MCP delivery. Separate provider tool ids may deliberately use the same command.
        check(re.fullmatch("[a-f0-9]{64}", key), "tool_id")
        record = root / key
        if not exists(record):
            record.mkdir(mode=0o700)
            put(
                record / "running",
                dict(
                    tool=key,
                    decision=receipt["decision"],
                    seq=receipt["seq"],
                    command=digest,
                    started=time.time(),
                    identity=ident,
                ),
            )
            return record, False
        check(not record.is_symlink(), "linked_tool")
        prior = read(record / "running")
        check(
            prior["identity"] == ident
            and prior["seq"] == receipt["seq"]
            and prior["decision"] == receipt["decision"]
            and prior["tool"] == key
            and prior["command"] == digest,
            "different_tool",
        )
        check((record / "completed").is_file(), "unfinished_tool")
    check(len(ids) == 1 and (record / "completed").is_file(), "ambiguous_tool")
    return record, True


async def follow(out, record):
    """The public harness omits the host process sampler."""
    await asyncio.Event().wait()


def _stamp(path):
    s = path.lstat()
    check(stat.S_ISREG(s.st_mode), "not_regular")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def verified_boundary(out, running, result):
    # Host acknowledgement and a complete point are both required. Do the
    # streaming readback outside the fence and compare stamps at publication.
    directory = out / "recovery"
    note = read(directory / "latest.json")
    progress = note["progress"]
    outcome = progress["outcome"]
    check(outcome["command_hash"] == running["command"], "unrelated_point")
    check(progress["tool_key"] == running["tool"], "wrong_tool_point")
    check(
        type(result["exit"]) is int and outcome["exit"] == result["exit"],
        "wrong_tool_exit",
    )
    check(outcome["skipped"] == 0, "incomplete_temporary")
    check(re.fullmatch("[a-f0-9]{64}", note["point"]), "invalid_point")
    stamps = {}
    for path, expected in (
        (directory / (note["point"] + ".point"), note["point"]),
        (
            directory / "temporary" / ("%d.json" % progress["completed_tools"]),
            outcome["temporary"],
        ),
    ):
        stamps[path] = _stamp(path)
        digest = hashlib.sha256()
        with path.open("rb") as src:
            for part in iter(lambda: src.read(1 << 20), b""):
                digest.update(part)
        check(digest.hexdigest() == expected, "corrupt_point")
    return note, stamps


async def guarded(bridge, execute, command):
    """Bridge.guard serializes commands. The host fence serializes admissions."""
    out = bridge.out
    task = asyncio.current_task()
    owner = bridge.owners[task]
    if bridge.serving.at_eof() or bridge.clients[owner][1].is_closing():
        raise ConnectionAbortedError("queued peer disconnected")
    active = out / "tool-active.json"
    record = None
    watcher = timer = None
    result = None
    try:
        with fence(out):
            if bridge.closing or bridge.stopping:
                raise Stopped("bridge_closed")
            remaining(out)
            check(not exists(active), "unresolved_active")
            check(
                set((out / "queued").iterdir()) == set(bridge.queued.values())
                and owner in bridge.queued,
                "unresolved_queue",
            )
            check(not exists(out / "recovery/pending.json"), "unresolved_boundary")
            record, reused = pin(out, command)
            if reused:
                done = read(record / "completed")
                check(done["tool"] == record.name and not done["detached"], "detached")
                append(record / "returns", dict(kind="cached_tool_result"))
                bridge.dequeue(owner)
                remaining(out)
                # The ledger is sorted JSON. Restore the original bridge order
                # on cache hits so replay has identical exit/stdout/stderr bytes.
                returned = done["returned"]
                return {k: returned[k] for k in ("exit", "stdout", "stderr")} | returned

            running = read(record / "running")
            atomic(active, enc(running))
            bridge.dequeue(owner)
            watcher = asyncio.create_task(follow(out, record))
            end = time.monotonic() + remaining(out)
            timer = asyncio.create_task(bridge.watchdog(task, end))
            bridge.active_record = record

        # No scheduling point between admission and handing control to the
        # executor. The runner rechecks the fence at its actual spawn boundary.
        result = await execute(command)
        remaining(out, end)
        note, stamps = verified_boundary(out, running, result)
        with tempfile.NamedTemporaryFile(dir=record) as staged:
            done = dict(
                ack=time.time(),
                tool=record.name,
                returned=result,
                point=note["point"],
                detached=bridge.serving.at_eof(),
            )
            staged.write(enc(done))
            staged.flush()
            os.fsync(staged.fileno())
            with fence(out):
                if bridge.stopping or bridge.closing:
                    raise Stopped("bridge_closed")
                check(read(active) == running, "active_changed")
                check(
                    bind(read(out / "start.json")) == running["identity"],
                    "identity_changed",
                )
                check(read(out / "recovery/latest.json") == note, "point_changed")
                check(not exists(out / "recovery/pending.json"), "unacked_point")
                check(
                    all(_stamp(p) == st for p, st in stamps.items()), "point_replaced"
                )
                remaining(out, end)
                os.link(staged.name, record / "completed")
                fd = os.open(record, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                active.unlink()
                bridge.active_record = None
        return result
    except BaseException as exc:
        reason = str(exc) if isinstance(exc, Stopped) else type(exc).__name__
        bridge.stop(reason)
        if record is not None:
            # Do not create a success marker from a late or partial return.
            append(
                record / "late.jsonl",
                dict(
                    reason=bridge.stop_reason,
                    mono=time.monotonic(),
                    returned_sha256=h(enc(result)) if result is not None else None,
                ),
            )
        raise
    finally:
        tasks = [t for t in (timer, watcher) if t is not None]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
