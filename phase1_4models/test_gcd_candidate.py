import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import gate_control as gate
import gcd_candidate
import gcd_guard
import pair_budget
import tool_watch


def denied(out, code="slot_budget"):
    reply = gate.refusal({"status": 400}, code, 29, 0)
    gate.receive(out, 29, reply)


class GateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def test_requires_pre_send_refusal(self):
        for reason, amount in [
            ("slot_budget", 42),
            ("meter_reset", 0),
            ("request_cap", 0),
            ("pair_budget", False),
        ]:
            self.assertNotIn(
                "budget_stop", gate.refusal({"status": 400}, reason, 1, amount)
            )
        for status, seq in [(200, 1), (400, 2)]:
            with self.assertRaises(ValueError):
                gate.receive(
                    self.out, 1, gate.refusal({"status": status}, "pair_budget", seq, 0)
                )
        self.assertIsNone(gate.read_stop(self.out))
        account = pair_budget.Account()
        account.snapshot(47_999_999, 47_999_999)
        with self.assertRaisesRegex(ValueError, "slot_budget") as ctx:
            account.authorize(1, 1)
        reply = gate.refusal({"status": 400}, str(ctx.exception), 29, account.inflight)
        gate.receive(self.out, 29, reply)
        self.assertEqual(gate.read_stop(self.out)["reason"], "slot_budget")
        with self.assertRaises(FileExistsError):
            denied(self.out)

    async def test_stop_with_silent_client(self):
        closed = asyncio.Event()

        async def client():
            try:
                denied(self.out, "pair_budget")
                await asyncio.Event().wait()
            finally:
                closed.set()

        async with asyncio.timeout(5):
            await gate.supervise(client, self.out)
        self.assertTrue(closed.is_set())
        event = json.loads((self.out / "public.jsonl").read_text())
        self.assertEqual(event["type"], "budget_stopped")
        self.assertNotIn("confirmed", event)
        with self.assertRaisesRegex(RuntimeError, "reused"):
            await gate.supervise(client, self.out)

    async def test_error_and_timeout_not_converted(self):
        async def client():
            raise RuntimeError("real failure")

        with self.assertRaisesRegex(RuntimeError, "real failure"):
            await gate.supervise(client, self.out)
        async with asyncio.timeout(5):
            ready = asyncio.Event()
            closed = asyncio.Event()

            async def hang():
                ready.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()

            parent = asyncio.create_task(gate.supervise(hang, self.out))
            await ready.wait()
            parent.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await parent
            self.assertTrue(closed.is_set())
            self.assertFalse((self.out / "public.jsonl").exists())

    async def test_preflight_failure(self):
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=1))
        )
        with self.assertRaisesRegex(RuntimeError, "before model"):
            await gcd_guard.require_inputs(env, dict(design="gcd"))
        self.assertEqual(env.exec.await_args.kwargs["user"], "ic_atlas")
        self.assertIn("spec_not_searchable", env.exec.await_args.kwargs["command"])
        with self.assertRaisesRegex(RuntimeError, "limited"):
            await gcd_guard.require_inputs(env, dict(design="other"))
        env.exec.assert_awaited_once()

    def test_cadence(self):
        self.assertLess(tool_watch.cadence("root_search"), tool_watch.cadence("eda"))
        self.assertGreater(
            tool_watch.cadence("eda", "writing", True),
            tool_watch.cadence("eda", "writing", False),
        )
        self.assertEqual(
            tool_watch.diagnosis("root_search", None, dict(pagemap_open=True), 0)[0],
            "pagemap_scan",
        )

    def test_sanitized_descriptor_without_proc_io_or_wchan(self):
        ident = "a" * 64
        (self.out / "trial").mkdir()
        (self.out / "trial/isolation.json").write_text(
            json.dumps(dict(container_id=ident))
        )
        cg = self.out / "docker" / ident
        cg.mkdir(parents=True)
        (cg / "cpu.stat").write_text("usage_usec 50\n")
        (cg / "cgroup.procs").write_text("42\n")
        pid = self.out / "42"
        (pid / "fd").mkdir(parents=True)
        (pid / "fdinfo").mkdir()
        (pid / "fd/4").symlink_to("/proc/901/pagemap")
        (pid / "fdinfo/4").write_text("pos:\t7000\n")
        (pid / "stat").write_text("42 (grep) R 1")
        (pid / "cgroup").write_text("0::/docker/" + ident)
        (pid / "comm").write_text("grep")
        data = tool_watch.sample(self.out, self.out, self.out)
        self.assertEqual(data["pagemap_offset"], 7000)
        self.assertNotIn("901", json.dumps(data))
        self.assertEqual(data["readers"], 0)


class Integration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if not (gcd_candidate.ROOT / "evidence/p12/pair").is_dir():
            raise unittest.SkipTest("requires the original private pair broker")
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        dest = cls.root / "stage"
        cls.manifest = gcd_candidate.stage(dest)
        cls.dest = dest
        spec = importlib.util.spec_from_file_location(
            "candidate_live", dest / "guest/live.py"
        )
        cls.live = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.live)

    def test_environment_diff(self):
        src = gcd_candidate.ROOT / "atlas/tasks/spec2gds/digital/gcd/environment"
        dst = self.dest / "environment"
        self.assertEqual(gcd_guard.sha(src / "Dockerfile"), gcd_guard.DOCKERFILE)
        self.assertEqual(
            (src / "Dockerfile").read_text(),
            (dst / "Dockerfile").read_text().replace("RUN chmod 0555 /app/spec\n", ""),
        )
        for p in src.rglob("*"):
            if p.is_file() and p.name != "Dockerfile":
                self.assertEqual(
                    gcd_guard.sha(p), gcd_guard.sha(dst / p.relative_to(src))
                )
        with self.assertRaises(FileExistsError):
            gcd_candidate.stage(self.dest)
        with self.assertRaises(ValueError):
            gcd_guard.stage_environment(dst, self.root / "wrong")

    async def run_client(self, mode):
        out = self.root / mode
        out.mkdir()
        (out / "limits.json").write_text('{"network":"test","target":"test"}')
        done = asyncio.Event()

        async def execute(command):
            try:
                if mode != "untrusted":
                    denied(out)
                (out / "ready").touch()
                await asyncio.Event().wait()
            finally:
                done.set()

        fake = r"""
import socket,sys,time,json,pathlib
sys.stdin.read()
s=socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
s.sendall(b'{"command":"grep -rl private /"}\n')
while not pathlib.Path(sys.argv[2]).exists():time.sleep(.01)
print(json.dumps({"type":"assistant","message":{"model":sys.argv[3]}}),flush=True)
time.sleep(12)
"""

        def cli(route, sock, ns, final):
            return [
                sys.executable,
                "-I",
                "-c",
                fake,
                str(sock),
                str(out / "ready"),
                "wrong" if mode == "wrong" else "<synthetic>",
            ]

        with (
            patch.object(self.live, "launch_cmd", cli),
            patch("platform_check.network_id", return_value="test"),
            patch("platform_check.platform_id", return_value="test"),
            patch.dict(os.environ, P1_GUEST_ALERTS="0"),
        ):
            async with asyncio.timeout(6):
                if mode == "budget":
                    await self.live.session("CO55", b"fixture", execute, out, "test")
                    self.assertEqual(
                        json.loads((out / "public.jsonl").read_text())["type"],
                        "budget_stopped",
                    )
                else:
                    with self.assertRaisesRegex(RuntimeError, "unexpected model"):
                        await self.live.session(
                            "CO55", b"fixture", execute, out, "test"
                        )
        self.assertTrue(done.is_set())
        data = (out / "tool-health.jsonl").read_text()
        self.assertIn("close_orphaned_connections", data)
        self.assertNotIn("private", data)
        self.assertNotIn(
            '"type": "final"',
            (out / "public.jsonl").read_text()
            if (out / "public.jsonl").exists()
            else "",
        )

    async def test_budget_with_running_command(self):
        await self.run_client("budget")

    async def test_untrusted_synthetic(self):
        await self.run_client("untrusted")

    async def test_wrong_model(self):
        await self.run_client("wrong")
