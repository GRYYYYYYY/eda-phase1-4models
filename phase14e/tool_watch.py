"""Separate diagnostic sampling from the authoritative session lifetime."""

import asyncio
import json
import math
import os
import re
import time

import uuid

from .adapters import Bridge
from .phase14e_lifecycle import Stopped, fence, invalidate, remaining
from .work_checkpoint import atomic, encode


def category(command):
    # Only a risk indicator. Shell syntax is never evaluated by the observer.
    if re.search(r"\bgrep\b[^;|\n]*?\s-\w*[rR]\w*\b[^;|\n]*?\s/(?=\s|$|[;|])", command):
        return "root_search"
    if re.search(r"\b(?:openroad|yosys|verilator|iverilog|make)\b", command):
        return "eda"
    return "other"


def sample(out):
    """No cgroup access in the public fixture."""
    return None


def diagnosis(kind, previous, now, queued):
    if now is None:
        return "metrics_unavailable", "inspect_guest_and_container"
    if now.get("pagemap_open"):
        return "pagemap_scan", "inspect_virtual_file_offset"
    if now["io_wait"]:
        return "io_wait", "inspect_storage_and_wait_channel"
    if now["pipe_wait"]:
        return "search_pipe_wait", "inspect_pipe_consumer"
    if now["special_input"]:
        return "special_file_open", "check_virtual_filesystem_read"
    if kind == "root_search" and now["search_processes"]:
        return "root_search", "check_scan_scope_and_blocked_read"
    if previous is None:
        return "baseline", "compare_next_sample"
    if now["readers"] and previous["readers"]:
        if now["write_chars"] > previous["write_chars"]:
            return "writing", "check_artifact_progress"
        if now["read_chars"] > previous["read_chars"]:
            return "reading", "check_input_progress"
    if queued:
        return "tool_lock_busy", "inspect_lock_holder"
    if now["cpu_usec"] > previous["cpu_usec"]:
        return "cpu_active", "check_stage_logs"
    return "no_visible_progress", "inspect_process_and_wait_channel"


def cadence(kind, state=None, advanced=False):
    if kind == "root_search":
        return 5 if state is None else 15
    if state in (
        "caller_disconnected",
        "pagemap_scan",
        "special_file_open",
        "search_pipe_wait",
        "tool_lock_busy",
    ):
        return 15
    if state in ("metrics_unavailable", "no_visible_progress", "io_wait"):
        return 30
    if kind == "eda":
        return 600 if advanced else 120
    return 120


def checkpoints(out):
    directory = out / "trial/agent/checkpoint_inputs"
    if directory.is_symlink() or not directory.is_dir():
        return 0
    return sum(1 for p in directory.glob("iter_*") if not p.is_symlink() and p.is_dir())


class WatchedBridge:
    """Keep protocol and serialization in Bridge. Own connection lifetime at session end."""

    def __init__(
        self,
        execute,
        emit,
        out,
        sock,
        *,
        interval=None,
        probe=sample,
        notify=None,
        terminate_group=None,
    ):
        if interval is None and "P1_CHECK_SECONDS" in os.environ:
            interval = float(os.environ["P1_CHECK_SECONDS"])
        if interval is not None and (not math.isfinite(interval) or interval <= 0):
            raise ValueError("invalid check interval")
        self.out, self.sock, self.probe = out, sock, probe
        self.interval = interval
        self.notify = notify or self.record
        self.clients = {}
        self.queued = {}
        self.owners = {}
        self.terminate_group = terminate_group
        self.cleanup_task = None
        self.active_record = None
        self.stopping = False
        self.stop_reason = None
        self.serving = None
        self.closing = False
        self.bridge = Bridge(self.wrap(execute), emit)

    def record(self, event):
        # No process names, arguments, paths, prompt contents or model text.
        line = json.dumps(dict(event, ts=time.time(), training_use="evaluation_only"))
        with (self.out / "tool-health.jsonl").open("a") as f:
            print(line, file=f)

    def report(self, **event):
        try:
            self.notify(event)
        except OSError:
            # Do not interfere with commands or teardown if the diagnostic sink fails.
            print("P1_HEALTH diagnostic_write_failed", flush=True)

    async def check(self, kind, started):
        previous = None
        delay = self.interval or cadence(kind)
        completed = checkpoints(self.out)
        unchanged = 0
        if kind == "root_search":
            self.report(
                event="risk",
                kind=kind,
                action="inspect_search_scope",
                alert=True,
                next_seconds=delay,
            )
        while True:
            await asyncio.sleep(delay)
            try:
                current = await asyncio.to_thread(self.probe, self.out)
            except (ValueError, KeyError, TypeError, OSError):
                current = None
            other = max(0, len(self.clients) - 1)
            state, action = diagnosis(kind, previous, current, other)
            if self.serving is not None and self.serving.at_eof():
                state, action = "caller_disconnected", "inspect_orphan_and_lock"
            count = checkpoints(self.out)
            advanced = count > completed
            completed = max(completed, count)
            unchanged = 0 if advanced else unchanged + 1
            alert = (
                state not in ("baseline", "writing", "reading", "cpu_active")
                or other > 0
                or unchanged >= 2
            )
            next_delay = self.interval or cadence(kind, state, advanced)
            if not advanced:
                next_delay = min(delay, next_delay)
            delay = next_delay
            self.report(
                event="inspect",
                alert=alert,
                checkpoints=count,
                # Directory counts and CPU use do not certify simulation progress.
                task_progress="unverified",
                mono=time.monotonic(),
                next_seconds=delay,
                elapsed=round(time.monotonic() - started, 3),
                kind=kind,
                lock_held=self.bridge.guard.locked(),
                other_clients=other,
                state=state,
                action=action,
                counters=current,
            )
            previous = current

    def wrap(self, execute):
        async def observed(command):
            self.serving = self.clients[self.owners[asyncio.current_task()]][0]
            monitor = asyncio.create_task(
                self.check(category(command), time.monotonic())
            )
            try:
                from .tool_trace import guarded

                return await guarded(self, execute, command)
            finally:
                self.serving = None
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)

        return observed

    async def dispatch(self, reader, writer):
        # Python 3.10 wait_for(readline) in Bridge can swallow cancellation
        # concurrent with a completed read. Keep an independent queue owner.
        owner = asyncio.current_task()
        inner = asyncio.create_task(self.bridge.call(reader, writer))
        self.owners[inner] = owner
        try:
            while owner in self.queued and not inner.done():
                await asyncio.wait({inner}, timeout=0.2)
                if owner in self.queued and reader.at_eof():
                    raise asyncio.CancelledError
            await asyncio.shield(inner)
        except asyncio.CancelledError:
            writer.transport.abort()
            inner.cancel()
            if owner in self.queued:
                # A second turn covers the completed-read cancellation race.
                await asyncio.sleep(0)
                if owner in self.queued and not inner.done():
                    inner.cancel()
            await asyncio.gather(inner, return_exceptions=True)
            raise
        finally:
            self.owners.pop(inner, None)

    def dequeue(self, task):
        # Caller holds the host fence. On successful admission tool-active is
        # already durable, so publishers never see a gap between queue and run.
        path = self.queued.get(task)
        if path is not None:
            path.unlink()
            self.queued.pop(task)

    def accept(self, reader, writer):
        if self.closing or self.stopping:
            writer.close()
            return
        try:
            with fence(self.out):
                remaining(self.out)
                folder = self.out / "queued"
                folder.mkdir(exist_ok=True, mode=0o700)
                path = folder / uuid.uuid4().hex
                atomic(path, encode(dict(mono=time.monotonic(), ts=time.time())))
                task = asyncio.create_task(self.dispatch(reader, writer))
                self.clients[task] = (reader, writer)
                self.queued[task] = path
                task.add_done_callback(self.done)
        except (OSError, Stopped) as exc:
            writer.close()
            self.stop(str(exc) if isinstance(exc, Stopped) else "queue_write_failed")
            return
        if self.bridge.guard.locked():
            self.report(event="queued", alert=True, action="inspect_lock_holder")

    def done(self, task):
        pair = self.clients.pop(task, None)
        if pair is not None:
            pair[1].close()
        if task in self.queued:
            try:
                with fence(self.out):
                    self.dequeue(task)
            except OSError:
                self.stop("queue_cleanup_failed")
        if not task.cancelled() and task.exception() is not None:
            self.report(event="handler_error", error=type(task.exception()).__name__)

    async def terminate(self, record, reason):
        # A cancelled asyncio task says nothing about container descendants.
        # Only the trusted runner can attest that the original group is empty.
        status = "unresolved"
        failure = None
        if self.terminate_group is not None:
            try:
                confirmed = await asyncio.wait_for(
                    self.terminate_group(self.out, reason), 5
                )
                if confirmed is True:
                    status = "confirmed"
            except Exception as exc:
                failure = type(exc).__name__
        event = dict(
            event="group_cleanup",
            tool=record.name,
            reason=reason,
            status=status,
            failure=failure,
            mono=time.monotonic(),
        )
        self.report(**event)
        atomic(record / "cleanup.json", encode(dict(event, ts=time.time())))
        return status

    def stop(self, reason):
        # No await until admissions are closed. Do not replace the first cause.
        self.stopping = True
        if self.stop_reason is None:
            self.stop_reason = reason
            try:
                invalidate(self.out, reason)
            except OSError as exc:
                self.report(
                    event="seal_write_failed", error=type(exc).__name__, alert=True
                )
        if self.active_record is not None and self.cleanup_task is None:
            self.cleanup_task = asyncio.create_task(
                self.terminate(self.active_record, self.stop_reason)
            )

    async def watchdog(self, task, end):
        # Neither silence nor diagnostic alerts are grounds for termination.
        while True:
            try:
                if self.stopping:
                    raise Stopped(self.stop_reason)
                left = remaining(self.out, end)
            except (OSError, Stopped) as exc:
                self.stop(str(exc) if isinstance(exc, Stopped) else "fence_read_failed")
                task.cancel()
                return
            await asyncio.sleep(min(0.2, left))

    async def __aenter__(self):
        self.server = await asyncio.start_unix_server(
            self.accept, path=self.sock, limit=256000
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.closing = True
        self.server.close()
        pending = {t: pair[1] for t, pair in self.clients.items() if not t.done()}
        if pending or self.active_record is not None or exc_type is not None:
            self.stop("client_ended" if exc_type is None else "client_aborted")
        if pending:
            self.report(
                event="client_ended",
                pending=len(pending),
                lock_held=self.bridge.guard.locked(),
                action="stop_and_reconcile",
            )
            for task, writer in pending.items():
                writer.transport.abort()
                task.cancel()
            _, left = await asyncio.wait(pending, timeout=2)
            if left:
                self.report(event="tasks_unresolved", pending=len(left), alert=True)
        if self.cleanup_task is not None:
            done, _ = await asyncio.wait({self.cleanup_task}, timeout=6)
            if (
                not done
                or self.cleanup_task.cancelled()
                or self.cleanup_task.exception()
            ):
                self.report(event="cleanup_unresolved", alert=True)
        await self.server.wait_closed()
