"""Offline faults. No Docker, external connections or historical execution."""

import asyncio
import base64
import errno
import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import (
    contract as c,
    phase14e_lifecycle as life,
    tool_trace,
    work_boundary as boundary,
)
from .tool_watch import WatchedBridge
from .work_checkpoint import atomic, unpack


def write(p, obj):
    atomic(p, c.enc(obj))


def unlocked(out):
    with (out / ".phase14e.lock").open("rb") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


async def until(predicate, limit=2):
    end = time.monotonic() + limit
    while not predicate():
        if time.monotonic() >= end:
            raise AssertionError("synthetic event timeout")
        await asyncio.sleep(0.005)


class Guest:
    """Emulate two read-only snapshots. Never execute guest code."""

    def __init__(self, fixture):
        self.f = fixture
        self.calls = 0
        self.bad = None

    async def snapshot(self, kind, prior, *, timeout_sec):
        self.calls += 1
        unlocked(self.f.out)
        if self.bad == "hang":
            await asyncio.sleep(60)
        if kind == "temporary":
            data = b"tmp-blob"
            key = c.h(data)
            record = dict(
                index={"tmp/result.txt": [[1, 2, 3, 4], key]},
                skipped=[],
                changed={key: base64.b64encode(data).decode()},
            )
            if self.bad == "skipped":
                record["skipped"] = ["tmp/skipped.txt"]
            if self.bad == "missing":
                record["changed"] = {}
            if self.bad == "corrupt":
                record["changed"][key] = "AQ=="
        else:
            record = {"constraint.sdc": "AQ=="}
            if self.bad == "fail":
                return SimpleNamespace(return_code=1)
            if self.bad == "incomplete":
                record = {}
        return SimpleNamespace(return_code=0, stdout=json.dumps(record))


class Fixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1.0
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.start = time.monotonic()
        self.out = Path(self.tmp.name) / "p14e-fixture-A-1"
        self.out.mkdir()
        for path in ("trial", "events"):
            (self.out / path).mkdir()
        self.history = self.out / "recovery"
        self.index = self.history / "latest.json"
        self.marker = self.history / "pending.json"
        self.active = self.out / "tool-active.json"
        self.seal = self.out / "invalid.json"
        self.clock = self.out / "solve-clock.json"
        self.deadline(10)
        self.meta = dict(
            arm="A",
            batch="p14e-fixture",
            attempt=self.out.name,
            input_sha256=c.PROMPT["A"],
            run_id=c.SLOT["A"],
            route="CO55",
            model=c.MODEL,
            canonical_model=c.MODEL,
            effort="high",
            commit=c.PIN,
            fixture=True,
            parent=None,
            training_use="evaluation_only",
        )
        self.ident = c.bind(self.meta)
        write(self.out / "start.json", self.meta)
        write(
            self.out / "trial/isolation.json",
            dict(actual_image_id="fake", context_sha256="fake"),
        )
        write(self.out / "restored.json", dict(temporary={}))
        (self.out / "private-tools.jsonl").write_bytes(b"{}\n")
        self.a, self.b = c.h(b"one"), c.h(b"two")
        self.commands = {self.a: c.h(b"alpha"), self.b: c.h(b"beta")}
        self.receipt = self.out / "events/000001.receipt"
        write(self.receipt.with_suffix(".post"), {"seq": 1})
        write(
            self.receipt,
            dict(
                identity=self.ident,
                tools=list(self.commands),
                commands=self.commands,
                seq=1,
                decision="fixture",
            ),
        )
        self.events = []
        self.starts = []
        self.connections = []
        self.signals = []
        self.guest = Guest(self)
        self.sock = str(self.out / "sock")

        # Never inspect the machine cgroups. Only the synthetic process is used.
        async def follow(*args):
            await asyncio.sleep(60)

        swap = patch.object(tool_trace, "follow", follow)
        swap.start()
        self.addCleanup(swap.stop)

    async def asyncTearDown(self):
        for _, writer in self.connections:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    def deadline(self, delta):
        write(self.clock, dict(deadline_mono=time.monotonic() + delta))

    def running(self, key):
        write(
            self.active,
            dict(
                tool=key,
                identity=self.ident,
                command=self.commands[key],
                seq=1,
                decision="fixture",
            ),
        )

    async def save(self, n=1, cmd="alpha", rc=0):
        await boundary.checkpoint(
            self.guest, self.out, self.start, n, cmd, rc, "ok", "", 20
        )

    async def ack(self):
        await until(self.marker.exists)
        info = c.read(self.marker)
        self.assertEqual(c.read(self.index)["point"], info["point"])
        self.marker.unlink()

    async def good(self):
        self.running(self.a)
        await asyncio.gather(self.ack(), self.save())
        note = c.read(self.index)
        progress, files = unpack(
            (self.history / (note["point"] + ".point")).read_bytes(),
            note["identity"],
            note["point"],
        )
        self.assertEqual(progress, note["progress"])
        self.assertEqual(files["constraint.sdc"], b"\x01")
        self.running(self.b)
        return self.index.read_bytes()

    async def dial(self, cmd):
        pair = await asyncio.open_unix_connection(self.sock)
        self.connections.append(pair)
        pair[1].write(c.enc(dict(command=cmd)) + b"\n")
        await pair[1].drain()
        return pair[0]

    def bridge(self, execute, callback=None):
        return WatchedBridge(
            execute,
            self.events.append,
            self.out,
            self.sock,
            notify=self.events.append,
            probe=lambda _: None,
            interval=0.025,
            terminate_group=callback,
        )

    async def idle(self, cmd):
        unlocked(self.out)
        self.starts.append(cmd)
        await asyncio.sleep(60)

    def has(self, key, name):
        return (self.out / "tools" / key / name).is_file()

    def queued(self):
        return list((self.out / "queued").glob("*"))

    async def active_and_queued(self):
        await self.dial("alpha")
        await until(lambda: len(self.starts) == 1)
        await self.dial("beta")
        await until(self.queued)
        await until(lambda: any(e.get("event") == "queued" for e in self.events))


class Deadlines(Fixture):
    async def test_equal_deadline_and_malformed_clock_fail_closed(self):
        with patch.object(life, "monotonic", return_value=50):
            for end in (50, 49.99, True, "50", None):
                write(self.clock, dict(deadline_mono=end))
                with self.assertRaises(life.Stopped):
                    life.remaining(self.out)
            write(self.clock, dict(deadline_mono=50.25))
            self.assertEqual(life.remaining(self.out), 0.25)
            with self.assertRaises(life.Stopped):
                life.remaining(self.out, 50)
            self.clock.unlink()
            with self.assertRaises(life.Stopped):
                life.remaining(self.out)

    async def test_deadline_while_active_no_release(self):
        async with self.bridge(self.idle):
            await self.active_and_queued()
            self.deadline(0.1)
            await until(self.seal.exists)
        self.assertEqual(c.read(self.seal)["reason"], "deadline")
        self.assertEqual(self.starts, ["alpha"])
        self.assertTrue(self.has(self.a, "late.jsonl"))
        self.assertFalse(self.has(self.a, "completed"))
        self.assertFalse(self.queued())
        self.assertTrue(any(e.get("status") == "unresolved" for e in self.events))

    async def test_late_result_rejected_even_if_executor_eats_cancel(self):
        async def execute(cmd):
            try:
                await self.idle(cmd)
            except asyncio.CancelledError:
                return dict(exit=0, stdout="late", stderr="")

        async with self.bridge(execute) as b:
            await self.dial("alpha")
            await until(lambda: self.starts)
            self.deadline(0.1)
            await until(lambda: self.starts and not b.clients)
        self.assertFalse(self.has(self.a, "completed"))
        self.assertTrue(
            c.read(self.out / "tools" / self.a / "late.jsonl")["returned_sha256"]
        )

    async def test_capture_timeout_stops_retry(self):
        self.running(self.a)
        self.deadline(0.12)
        self.guest.bad = "hang"
        with self.assertRaises(life.Stopped):
            await asyncio.wait_for(self.save(), 1)
        self.assertEqual(self.guest.calls, 1)
        self.assertFalse(self.index.exists() or self.marker.exists())

    async def test_ack_wait_stops_at_hard_limit(self):
        self.running(self.a)
        task = asyncio.create_task(self.save())
        await until(self.marker.exists)
        self.deadline(0.05)
        with self.assertRaises(life.Stopped):
            await asyncio.wait_for(task, 1)
        self.assertTrue(self.marker.exists())
        self.assertEqual(c.read(self.marker)["point"], c.read(self.index)["point"])

    async def test_deadline_crossed_while_queued_no_pin(self):
        async with self.bridge(self.idle) as b:
            async with b.bridge.guard:
                await self.dial("alpha")
                await until(self.queued)
                self.deadline(-0.01)
            await until(self.seal.exists)
        self.assertFalse(self.starts or self.queued() or self.has(self.a, "running"))

    async def test_cutoff_during_prepare_preserves_last_complete_point(self):
        old = await self.good()

        def expire_after_cache(path, data):
            atomic(path, data)
            if path == self.history / "temporary/latest.json":
                self.deadline(-1)

        with patch.object(boundary, "atomic", expire_after_cache):
            with self.assertRaises(life.Stopped):
                await self.save(2, "beta")
        self.assertEqual(self.index.read_bytes(), old)
        self.assertFalse(self.marker.exists())
        self.assertIn("tmp/result.txt", boundary._previous_tmp(self.out, self.history))


class Queue(Fixture):
    async def test_live_silent_nonzero_and_replay_only_once(self):
        async def execute(cmd):
            self.starts.append(cmd)
            await asyncio.sleep(0.09)
            await asyncio.gather(self.ack(), self.save(rc=2))
            return dict(exit=2, stdout="ok", stderr="")

        async with self.bridge(execute) as b:
            for _ in range(2):
                reader = await self.dial("alpha")
                reply = json.loads(await asyncio.wait_for(reader.readline(), 2))
                self.assertEqual(reply, dict(exit=2, stdout="ok", stderr=""))
            await until(lambda: not b.clients)
        self.assertTrue(self.has(self.a, "completed"))
        self.assertTrue(any(e.get("event") == "inspect" for e in self.events))
        self.assertFalse(self.active.exists() or self.seal.exists() or self.queued())
        self.assertEqual(self.starts, ["alpha"])

    async def test_exit_and_queue_terminate_own_process_group(self):
        proc = None

        async def execute(cmd):
            nonlocal proc
            unlocked(self.out)
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-IB",
                "-c",
                "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); "
                "print('ready',flush=True); time.sleep(30)",
                start_new_session=True,
                stdout=asyncio.subprocess.PIPE,
            )
            self.assertEqual(await proc.stdout.readline(), b"ready\n")
            self.starts.append(cmd)
            await proc.wait()

        async def terminate(out, reason):
            unlocked(out)
            self.assertEqual(reason, "client_ended")
            self.assertTrue(self.seal.exists())
            self.assertEqual(os.getpgid(proc.pid), proc.pid)
            for sig in [signal.SIGTERM, signal.SIGKILL]:
                os.killpg(proc.pid, sig)
                self.signals.append(sig)
                try:
                    await asyncio.wait_for(proc.wait(), 0.08)
                    break
                except asyncio.TimeoutError:
                    pass
            await proc.wait()
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                return True
            return False

        try:
            async with self.bridge(execute, terminate):
                await self.active_and_queued()
            self.assertEqual(self.signals, [signal.SIGTERM, signal.SIGKILL])
            self.assertEqual(proc.returncode, -signal.SIGKILL)
            self.assertEqual(self.starts, ["alpha"])
            self.assertFalse(self.queued() or self.has(self.b, "running"))
            self.assertFalse(self.has(self.a, "completed"))
            self.assertTrue(self.active.exists())
            cleanup = c.read(self.out / "tools" / self.a / "cleanup.json")
            self.assertEqual(cleanup["status"], "confirmed")
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()

    async def test_admitted_connections_recheck_seal_before_pin(self):
        async with self.bridge(self.idle) as b:
            async with b.bridge.guard:
                await self.dial("alpha")
                await self.dial("beta")
                await until(lambda: len(self.queued()) == 2)
                life.invalidate(self.out, "sealed_before_dispatch")
            await until(lambda: not b.clients)
        self.assertFalse(self.starts or self.queued() or self.active.exists())
        self.assertFalse(self.has(self.a, "running") or self.has(self.b, "running"))

    async def test_two_concurrent_clients_one_execution(self):
        async def execute(cmd):
            self.starts.append(cmd)
            await asyncio.gather(self.ack(), self.save())
            return dict(exit=0, stdout="ok", stderr="")

        async with self.bridge(execute) as b:
            async with b.bridge.guard:
                first = await self.dial("alpha")
                second = await self.dial("alpha")
                await until(lambda: len(self.queued()) == 2)
            replies = await asyncio.wait_for(
                asyncio.gather(first.readline(), second.readline()), 3
            )
            await until(lambda: not b.clients)
        self.assertEqual(self.starts, ["alpha"])
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(json.loads(replies[0])["exit"], 0)
        self.assertFalse(self.queued() or self.seal.exists())

    async def test_broker_seal_rechecked_after_queue(self):
        async with self.bridge(self.idle) as b:
            await self.active_and_queued()
            life.invalidate(self.out, "broker_rejection")
            await until(lambda: not b.clients)
        self.assertEqual(c.read(self.seal)["reason"], "broker_rejection")
        self.assertEqual(self.starts, ["alpha"])
        self.assertFalse(self.queued() or self.has(self.b, "running"))

    async def test_cancel_queued_task(self):
        async with self.bridge(self.idle) as b:
            await self.active_and_queued()
            next(iter(b.queued)).cancel()
            await until(lambda: not self.queued())
            self.assertEqual(self.starts, ["alpha"])
            self.assertFalse(self.has(self.b, "running") or self.seal.exists())

    async def test_disconnected_queue_never_starts(self):
        async with self.bridge(self.idle):
            await self.active_and_queued()
            self.connections[-1][1].close()
            await until(lambda: not self.queued())
            self.assertEqual(self.starts, ["alpha"])
            self.assertFalse(self.has(self.b, "running"))

    async def test_post_without_receipt_never_starts(self):
        write(self.out / "events/000002.post", {"seq": 2})
        async with self.bridge(self.idle):
            await self.dial("alpha")
            await until(self.seal.exists)
        self.assertFalse(self.starts or self.active.exists() or self.queued())

    async def test_stale_foreign_queue_claim_is_unresolved(self):
        folder = self.out / "queued"
        folder.mkdir()
        write(folder / "orphan", {"mono": 0})
        async with self.bridge(self.idle):
            await self.dial("alpha")
            await until(self.seal.exists)
        self.assertFalse(self.starts or self.active.exists())
        self.assertEqual(self.queued(), [folder / "orphan"])

    async def test_damaged_point_after_ack_blocks_completion(self):
        async def execute(cmd):
            await asyncio.gather(self.ack(), self.save())
            point = self.history / (c.read(self.index)["point"] + ".point")
            point.write_bytes(b"half")
            return dict(exit=0, stdout="ok", stderr="")

        async with self.bridge(execute):
            await self.dial("alpha")
            await until(self.seal.exists)
        self.assertTrue(self.active.exists())
        self.assertFalse(self.has(self.a, "completed"))

    async def test_already_sealed_before_accept(self):
        write(self.out / "client-ended.json", {})
        async with self.bridge(self.idle):
            try:
                await self.dial("alpha")
            except ConnectionError:
                pass
            await until(self.seal.exists)
        self.assertFalse(self.starts or self.queued() or self.active.exists())

    async def test_restart_unresolved_active_and_failing_group_callback(self):
        async def fail(out, reason):
            raise OSError("synthetic only")

        async with self.bridge(self.idle, fail) as b:
            await self.dial("alpha")
            await until(lambda: self.starts)
            next(iter(b.clients)).cancel()
            await until(lambda: self.seal.exists() and not b.clients)
        self.assertEqual(
            c.read(self.out / "tools" / self.a / "cleanup.json")["status"], "unresolved"
        )
        self.assertTrue(self.active.exists())
        # Model a lost seal on replay. A durable active claim still forbids reuse.
        self.seal.unlink()
        async with self.bridge(self.idle):
            await self.dial("beta")
            await until(self.seal.exists)
        self.assertEqual(self.starts, ["alpha"])
        self.assertFalse(self.has(self.b, "running"))


class Backup(Fixture):
    async def failed(self, old):
        task = asyncio.create_task(self.save(2, "beta"))
        try:
            await until(self.marker.exists)
            self.assertIsNone(c.read(self.marker)["point"])
            self.assertEqual(self.index.read_bytes(), old)
            self.assertTrue((self.history / "error-2-1.json").exists())
            self.marker.unlink()
            await asyncio.sleep(0.015)
            life.invalidate(self.out, "abandon_failed_backup")
            with self.assertRaises(life.Stopped):
                await asyncio.wait_for(task, 1)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_keep_last_two_complete_points(self):
        old = json.loads(await self.good())
        await asyncio.gather(self.ack(), self.save(2, "beta"))
        second = c.read(self.index)
        self.assertEqual(old["point"], second["previous"])
        self.running(self.a)
        await asyncio.gather(self.ack(), self.save(3, "alpha"))
        last = c.read(self.index)
        self.assertEqual(second["point"], last["previous"])
        self.assertEqual(
            {p.stem for p in self.history.glob("*.point")},
            {second["point"], last["point"]},
        )
        with self.assertRaises(ValueError):
            await self.save(3, "alpha")
        self.assertEqual(last, c.read(self.index))

    async def test_guest_failure_no_hanging_retry_after_seal(self):
        old = await self.good()
        self.guest.bad = "fail"
        await self.failed(old)
        self.assertEqual(self.guest.calls, 3)

    async def test_partial_guest_or_missing_temp_evidence(self):
        old = await self.good()
        for fault in ("incomplete", "skipped", "corrupt", "missing"):
            with self.subTest(fault=fault):
                if fault == "missing":
                    (self.history / "temporary" / c.h(b"tmp-blob")).unlink()
                self.guest.bad = fault
                await self.failed(old)
                self.seal.unlink()

    async def test_interrupted_rename_no_promotion(self):
        old = await self.good()
        original = os.replace

        def interrupted(src, dst):
            if dst == self.index:
                raise InterruptedError("simulated interrupted rename")
            original(src, dst)

        with patch.object(os, "replace", interrupted):
            await self.failed(old)
        self.assertEqual(self.index.read_bytes(), old)
        self.assertEqual(c.read(self.history / "temporary/latest.json")["tool"], 1)

    async def test_read_only_directory_as_privileged_user(self):
        old = await self.good()
        self.history.chmod(0o500)
        try:
            with self.assertRaises(PermissionError):
                await self.save(2, "beta")
            self.assertFalse(self.marker.exists())
            self.assertEqual(self.index.read_bytes(), old)
            self.assertEqual(self.guest.calls, 2)
        finally:
            self.history.chmod(0o700)

    async def test_read_only_injected_erofs(self):
        old = await self.good()

        def deny(path, data):
            if path.suffix == ".point":
                raise OSError(errno.EROFS, "synthetic read-only mount")
            atomic(path, data)

        with patch.object(boundary, "atomic", deny):
            await self.failed(old)

    async def test_half_point_rejected_by_readback(self):
        old = await self.good()

        def truncate(path, data):
            atomic(path, data[:10] if path.suffix == ".point" else data)

        with patch.object(boundary, "atomic", truncate):
            await self.failed(old)
        note = c.read(self.index)
        self.assertEqual(
            c.h((self.history / (note["point"] + ".point")).read_bytes()), note["point"]
        )

    async def test_cancel_during_capture_preserves_prior_index(self):
        old = await self.good()
        self.guest.bad = "hang"
        task = asyncio.create_task(self.save(2, "beta"))
        await until(lambda: self.guest.calls == 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.index.read_bytes(), old)
        self.assertFalse(self.marker.exists())

    async def test_seal_between_stage_and_commit(self):
        old = await self.good()

        def stop_after_point(path, data):
            atomic(path, data)
            if path.suffix == ".point":
                life.invalidate(self.out, "seal_during_stage")

        with patch.object(boundary, "atomic", stop_after_point):
            with self.assertRaises(life.Stopped):
                await self.save(2, "beta")
        self.assertEqual(self.index.read_bytes(), old)
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
