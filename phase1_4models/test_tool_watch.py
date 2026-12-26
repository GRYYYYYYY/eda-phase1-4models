import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import tool_watch as watch


def counters(**changes):
    d = dict(readers=1, read_chars=0, write_chars=0, io_wait=0,
             cpu_usec=0, running=0, search_processes=0, special_input=0, pipe_wait=0)
    d.update(changes)
    return d


class SampleTest(unittest.TestCase):
    def test_scoped_counter_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ident = "a" * 64
            (root / "trial").mkdir()
            meta = root / "trial/isolation.json"
            meta.write_text(json.dumps(dict(container_id=ident)))
            c = root / "docker" / ident
            c.mkdir(parents=True)
            (c / "cpu.stat").write_text("usage_usec 150\n")
            (c / "cgroup.procs").write_text("42\n43\n44\n")
            for i in ["42", "43"]:
                p = root / i
                p.mkdir()
                (p / "cgroup").write_text("0::/docker/" + (ident if i == "42" else "b"*64))
                (p / "stat").write_text(i + " (grep) S 1 2 3")
                (p / "comm").write_text("grep\n")
                (p / "wchan").write_text("pipe_read")
                (p / "fd").mkdir()
                (p / "fd/4").symlink_to("/proc/fixture")
                (p / "io").write_text("rchar: 32\nwchar: 64\n")
            self.assertEqual(watch.sample(root, root, root), counters(
                cpu_usec=150, search_processes=1, read_chars=32, write_chars=64,
                pipe_wait=1, special_input=1))
            meta.write_text(json.dumps(dict(container_id="../unsafe")))
            with self.assertRaises(ValueError):
                watch.sample(root, root, root)

    def test_different_evidence_different_actions(self):
        for sample, queued, expected in [
            (None, 0, "metrics_unavailable"),
            (counters(pipe_wait=1), 0, "search_pipe_wait"),
            (counters(special_input=1), 0, "special_file_open"),
            (counters(io_wait=1), 0, "io_wait"),
            (counters(write_chars=10), 0, "writing"),
            (counters(read_chars=5), 0, "reading"),
            (counters(cpu_usec=1), 0, "cpu_active"),
            (counters(), 1, "tool_lock_busy"),
            (counters(), 0, "no_visible_progress"),
        ]:
            self.assertEqual(watch.diagnosis("eda", counters(), sample, queued)[0], expected)


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sock = self.root / "eda.sock"
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.stopped = asyncio.Event()
        self.events = []
        self.calls = []

    async def execute(self, command):
        self.calls.append(command)
        self.started.set()
        try:
            await self.release.wait()
            return dict(exit=0, stdout="ok", stderr="")
        finally:
            self.stopped.set()

    async def send(self, cmd):
        r, w = await asyncio.open_unix_connection(self.sock)
        self.addCleanup(w.close)
        w.write(json.dumps(dict(command=cmd)).encode()+b"\n")
        await w.drain()
        return r

    def bridge(self, probe):
        return watch.WatchedBridge(self.execute, lambda e: None, self.root, self.sock,
                                   interval=.01, probe=probe, notify=self.events.append)

    async def wait_inspections(self, n):
        async with asyncio.timeout(3):
            while sum(e["event"] == "inspect" for e in self.events) < n:
                await asyncio.sleep(.005)

    async def test_slow_command_survives_checks(self):
        def probe(out):
            return counters(write_chars=len(self.events)+1)
        async with self.bridge(probe) as gate:
            r = await self.send("openroad example.tcl")
            await self.wait_inspections(3)
            self.assertEqual(self.events[-1]["state"], "writing")
            self.assertTrue(gate.bridge.guard.locked())
            self.assertFalse(self.stopped.is_set())
            self.release.set()
            self.assertEqual(json.loads(await r.readline())["stdout"], "ok")
        self.assertEqual(len(self.calls), 1)

    async def test_no_evidence_does_not_invent_a_stall(self):
        async with self.bridge(watch.sample):
            await self.send("openroad test.tcl")
            await self.wait_inspections(2)
            self.assertEqual(self.events[-1]["state"], "metrics_unavailable")
            self.assertFalse(self.stopped.is_set())

    async def test_disconnect_revokes_queued_and_active(self):
        async with asyncio.timeout(3):
            with self.assertRaisesRegex(RuntimeError, "client ended"):
                async with self.bridge(lambda out: counters(search_processes=1)) as gate:
                    await self.send("grep -rl confidential / | head")
                    await self.started.wait()
                    await self.send("must-not-run")
                    await self.wait_inspections(2)
                    self.assertEqual(self.events[-1]["state"], "root_search")
                    self.assertEqual(self.events[-1]["other_clients"], 1)
                    self.assertFalse(self.stopped.is_set())
                    raise RuntimeError("client ended")
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.stopped.is_set())
        self.assertFalse(gate.bridge.guard.locked())
        self.assertEqual(self.events[-1]["pending"], 2)
        self.assertNotIn("confidential", json.dumps(self.events))

    async def test_peer_lost_is_observed_without_cancelling_tool(self):
        async with self.bridge(lambda out: counters()) as gate:
            _, w = await asyncio.open_unix_connection(self.sock)
            w.write(b'{"command":"grep -r /"}\n')
            await w.drain()
            await self.started.wait()
            w.close()
            await w.wait_closed()
            await self.wait_inspections(2)
            self.assertEqual(self.events[-1]["state"], "caller_disconnected")
            self.assertTrue(gate.bridge.guard.locked())
            self.assertFalse(self.stopped.is_set())
        self.assertTrue(self.stopped.is_set())

    async def test_staged_native_session_error_and_close(self):
        # Real Unix socket, local fake client, no provider or container access.
        folder = self.root / "guest"
        watch.stage(folder)
        spec = importlib.util.spec_from_file_location("future_live", folder/"live.py")
        live = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(live)
        (self.root/"limits.json").write_text('{"network":"fixture","target":"fixture"}')
        fake = """
import sys,socket,json,time
sys.stdin.read()
s=socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
s.sendall(b'{"command":"grep -rl confidential /"}\\n')
time.sleep(.15)
print(json.dumps({"type":"assistant","message":{"model":"<synthetic>"}}),flush=True)
time.sleep(4)
"""
        def cli(route, sock, ns, final):
            return [sys.executable, "-I", "-c", fake, str(sock)]
        with (patch.object(live,"launch_cmd",cli),
              patch("platform_check.network_id", return_value="fixture"),
              patch("platform_check.platform_id", return_value="fixture"),
              patch.dict(os.environ, P1_CHECK_SECONDS=".01", P1_GUEST_ALERTS="0")):
            async with asyncio.timeout(3):
                with self.assertRaisesRegex(RuntimeError, "unexpected model"):
                    await live.session("CO55", b"fixture", self.execute, self.root, "fixture")
        self.assertTrue(self.stopped.is_set())
        data = (self.root/"tool-health.jsonl").read_text()
        self.assertNotIn("confidential", data)
        self.assertIn("close_orphaned_connections", data)
        self.assertNotIn('"type": "final"', (self.root/"public.jsonl").read_text())
