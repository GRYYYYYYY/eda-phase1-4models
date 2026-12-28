"""Shared host-side admission and publication fence. Does not grant POST authority."""

from contextlib import contextmanager
import fcntl
import json
import math
import os
from time import monotonic, time

from .work_checkpoint import atomic, encode


class Stopped(ValueError):
    """Permanent for this attempt, including malformed clocks."""


@contextmanager
def fence(out):
    """Take only for short local transactions. Never await a tool or reply here."""
    fd = os.open(
        out / ".phase14e.lock",
        os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
        0o600,
    )
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def remaining(out, limit=None):
    """Check with fence held for admission. An unlocked read is only a stop hint."""
    for name in (
        "invalid.json",
        "sealed",
        "closed.json",
        "client-ended.json",
        "trial/agent_clock_end.json",
    ):
        if exists(out / name):
            raise Stopped(name)
    try:
        path = out / "solve-clock.json"
        if path.is_symlink() or not path.is_file():
            raise ValueError("clock")
        end = json.loads(path.read_bytes())["deadline_mono"]
        if type(end) not in (int, float) or not math.isfinite(end):
            raise ValueError("clock")
        if limit is not None:
            if type(limit) not in (int, float) or not math.isfinite(limit):
                raise ValueError("limit")
            end = min(limit, end)
    except (OSError, KeyError, ValueError, TypeError, OverflowError) as exc:
        raise Stopped("clock_invalid") from exc
    left = end - monotonic()
    if left <= 0:
        raise Stopped("deadline")
    return left


def invalidate(out, reason):
    """Keep the first cause, including an existing broker rejection."""
    with fence(out):
        path = out / "invalid.json"
        if not exists(path):
            atomic(
                path,
                encode(
                    dict(
                        reason=reason,
                        ts=time(),
                        mono=monotonic(),
                        source="tool_lifecycle",
                    )
                ),
            )
