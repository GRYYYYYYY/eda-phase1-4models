"""Trusted broker-to-runner budget stops. A client message cannot authorize a stop."""

import asyncio
import json
import os
import tempfile
import time

CODES = ("slot_budget", "pair_budget")
MARKER = "budget-stop.json"


def refusal(reply, reason, seq, inflight):
    # Only a pre-send rejection with no outstanding payment can end work this way.
    if reason in CODES and type(inflight) is int and inflight == 0:
        return dict(reply, budget_stop={"reason": reason, "seq": seq, "inflight": 0})
    return reply


def validate(row):
    if (
        not isinstance(row, dict)
        or set(row) != {"reason", "seq", "inflight"}
        or row["reason"] not in CODES
        or type(row["seq"]) is not int
        or row["seq"] <= 0
        or type(row["inflight"]) is not int
        or row["inflight"] != 0
    ):
        raise ValueError("invalid budget stop")
    return row


def receive(out, seq, reply):
    # Called in the guest relay before returning any error payload to the client.
    if "budget_stop" not in reply:
        return
    row = validate(reply["budget_stop"])
    if reply["status"] != 400 or row["seq"] != seq:
        raise ValueError("budget stop mismatch")
    with tempfile.NamedTemporaryFile(dir=out, mode="w") as tmp:
        json.dump(row, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, out / MARKER)
    print("P1_BUDGET_STOP", row["seq"], row["reason"], flush=True)


def read_stop(out):
    path = out / MARKER
    if path.is_symlink():
        raise ValueError("linked stop marker")
    try:
        return validate(json.loads(path.read_bytes()))
    except FileNotFoundError:
        return None


class RelayStop(Exception):
    """The authoritative local rejection preceded the client's error event."""


async def supervise(client, out):
    if read_stop(out) is not None:
        raise RuntimeError("reused budget marker")
    task = asyncio.create_task(client())
    try:
        # This is an internal cancellation signal, separate from long tool inspections.
        while not task.done():
            await asyncio.wait({task}, timeout=0.5)
            if read_stop(out) is not None:
                break
        stop = read_stop(out)
        if stop is None:
            return await task
        if not task.done():
            task.cancel()
        try:
            await task
        except (asyncio.CancelledError, RelayStop):
            if asyncio.current_task().cancelling():
                raise
        # No fabricated final/assistant event. The official runner still owns sealing.
        with (out / "public.jsonl").open("a") as f:
            print(
                json.dumps(
                    dict(
                        type="budget_stopped",
                        ts=time.time(),
                        training_use="evaluation_only",
                        **stop,
                    )
                ),
                file=f,
            )
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
