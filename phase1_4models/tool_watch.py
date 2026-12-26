"""Diagnostic checkpoints for future Harbor guests. Never time out a tool here."""

import asyncio
import json
import math
import os
from pathlib import Path
import re
import shutil
import time

from adapters import Bridge


def category(command):
    # Only a risk indicator. Shell syntax is never evaluated by the observer.
    if re.search(r"\bgrep\b[^;|\n]*?\s-\w*[rR]\w*\b[^;|\n]*?\s/(?=\s|$|[;|])", command):
        return "root_search"
    if re.search(r"\b(?:openroad|yosys|verilator|iverilog|make)\b", command):
        return "eda"
    return "other"


def sample(out, cgroups=Path("/sys/fs/cgroup"), proc=Path("/proc")):
    """Read the current container's counters from the guest OS, outside the tool lock."""
    meta = json.loads((out / "trial/isolation.json").read_bytes())
    ident = meta["container_id"]
    if not re.fullmatch("[0-9a-f]{64}", ident):
        raise ValueError("container_id")
    paths = (
        cgroups / "docker" / ident,
        cgroups / "system.slice" / f"docker-{ident}.scope",
    )
    group = next((p for p in paths if p.is_dir()), None)
    if group is None:
        raise FileNotFoundError("container cgroup")
    stats = dict(s.split() for s in (group / "cpu.stat").read_text().splitlines())
    result = dict(
        cpu_usec=int(stats["usage_usec"]),
        running=0,
        io_wait=0,
        readers=0,
        read_chars=0,
        write_chars=0,
        search_processes=0,
        special_input=0,
        pipe_wait=0,
    )
    for pid in (group / "cgroup.procs").read_text().split():
        if not pid.isdecimal():
            continue
        try:
            folder = proc / pid
            # A PID may have been reallocated since the cgroup snapshot.
            if ident not in (folder / "cgroup").read_text():
                continue
            state = (folder / "stat").read_text().rsplit(")", 1)[1].split()[0]
            result["running"] += state == "R"
            result["io_wait"] += state == "D"
            if (folder / "comm").read_bytes().strip() in (b"grep", b"find", b"rg"):
                result["search_processes"] += 1
                # Read link metadata only. Never open the descriptor's target.
                try:
                    wait = (folder / "wchan").read_text().strip()
                    result["pipe_wait"] += wait in (
                        "pipe_read",
                        "pipe_write",
                        "wait_for_partner",
                    )
                except OSError:
                    pass
                try:
                    for fd in (folder / "fd").iterdir():
                        if fd.name in ("0", "1", "2"):
                            continue
                        try:
                            target = os.readlink(fd)
                        except OSError:
                            continue
                        if target.startswith(("/proc/", "/sys/", "/dev/")):
                            result["special_input"] += 1
                            if target.startswith("/proc/") and target.endswith(
                                "/pagemap"
                            ):
                                result["pagemap_open"] = True
                                try:
                                    result["pagemap_offset"] = int(
                                        (folder / "fdinfo" / fd.name)
                                        .read_text()
                                        .splitlines()[0]
                                        .split()[1]
                                    )
                                except (OSError, IndexError, ValueError):
                                    pass
                            break
                except OSError:
                    pass
            counts = dict(
                s.split(": ", 1) for s in (folder / "io").read_text().splitlines()
            )
            result["read_chars"] += int(counts["rchar"])
            result["write_chars"] += int(counts["wchar"])
            result["readers"] += 1
        except (IndexError, OSError, UnicodeError, ValueError, KeyError):
            continue
    return result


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
        self, execute, emit, out, sock, *, interval=None, probe=sample, notify=None
    ):
        if interval is None and "P1_CHECK_SECONDS" in os.environ:
            interval = float(os.environ["P1_CHECK_SECONDS"])
        if interval is not None and (not math.isfinite(interval) or interval <= 0):
            raise ValueError("invalid check interval")
        self.out, self.sock, self.probe = out, sock, probe
        self.interval = interval
        self.notify = notify or self.record
        self.clients = {}
        self.serving = None
        self.closing = False
        self.bridge = Bridge(self.wrap(execute), emit)

    def record(self, event):
        # No process names, arguments, paths, prompt contents or model text.
        line = json.dumps(dict(event, ts=time.time(), training_use="evaluation_only"))
        with (self.out / "tool-health.jsonl").open("a") as f:
            print(line, file=f)
        if os.getenv("P1_GUEST_ALERTS") == "1":
            try:
                fd = os.open("/dev/console", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
                try:
                    os.write(fd, ("P1_HEALTH " + line + "\n").encode())
                finally:
                    os.close(fd)
            except OSError:
                pass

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
            self.serving = self.clients[asyncio.current_task()][0]
            monitor = asyncio.create_task(
                self.check(category(command), time.monotonic())
            )
            try:
                return await execute(command)
            finally:
                self.serving = None
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)

        return observed

    def accept(self, reader, writer):
        if self.closing:
            writer.close()
            return
        task = asyncio.create_task(self.bridge.call(reader, writer))
        self.clients[task] = (reader, writer)
        if self.bridge.guard.locked():
            self.report(event="queued", alert=True, action="inspect_lock_holder")
        task.add_done_callback(self.done)

    def done(self, task):
        self.clients.pop(task, None)
        if not task.cancelled() and task.exception() is not None:
            self.report(event="handler_error", error=type(task.exception()).__name__)

    async def __aenter__(self):
        self.server = await asyncio.start_unix_server(
            self.accept, path=self.sock, limit=256000
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        # The native client has already exited. Close every stream before wait_closed,
        # including queued callers. Only the official runner seals the solve container.
        self.closing = True
        self.server.close()
        pending = {t: pair[1] for t, pair in self.clients.items() if not t.done()}
        if pending:
            self.report(
                event="client_ended",
                lock_held=self.bridge.guard.locked(),
                pending=len(pending),
                action="close_orphaned_connections",
            )
            for task, writer in pending.items():
                writer.transport.abort()
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await self.server.wait_closed()


def stage(folder):
    """Prepare an isolated copy for the next guest without editing pinned replay inputs."""
    src = Path(__file__).resolve()
    text = (src.parent / "live.py").read_text()
    original = """        srv = await asyncio.start_unix_server(
            Bridge(execute, emit).call, path=sock, limit=256000
        )
        async with srv:"""
    if text.count(original) != 1:
        raise ValueError("review the updated live.session before staging")
    replacement = """        from tool_watch import WatchedBridge
        async with WatchedBridge(execute, emit, out, sock):"""
    changed = text.replace(original, replacement)
    compile(changed, "live.py", "exec")
    folder.mkdir(mode=0o700)
    (folder / "live.py").write_text(changed)
    shutil.copyfile(src, folder / src.name)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    stage(parser.parse_args().stage)
