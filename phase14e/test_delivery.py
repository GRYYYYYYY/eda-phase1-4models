"""No model, runner, private prompt or outbound transport is needed."""

import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from . import contract as c, relay, session, tool_binding as guard


class Delivery(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.out = out = Path(root.name) / "demo-A-1"
        start = dict(
            batch="demo",
            arm="A",
            attempt=out.name,
            fixture=True,
            input_sha256=c.PROMPT["A"],
            run_id=c.SLOT["A"],
            route="CO55",
            canonical_model=c.MODEL,
            model=c.MODEL,
            effort="high",
            commit=c.PIN,
            training_use="evaluation_only",
        )
        d = out / "events"
        d.mkdir(parents=True)
        b = self.book = SimpleNamespace(
            out=out,
            d=d,
            start=start,
            prev=[],
            ident=c.bind(start),
            blocked=False,
            file=lambda n, ext: d / f"{n:06d}.{ext}",
        )
        c.put(out / "start.json", start)
        c.put(d / "identity", dict(key=b.ident))
        c.put(out / "solve-clock.json", dict(deadline_mono=time.monotonic() + 90))
        self.meta = dict(
            session_id=str(UUID(int=1, version=4)),
            device_id="0" * 64,
            account_uuid="",
            cc_entrypoint="test",
        )
        self.body = self.request()
        with guard.session_lock(out):
            scope = session.verify_client(b, self.body)
        key = self.key = c.h(b"call-1")
        cmd = c.h(b"sample")
        self.prior = prior = dict(
            identity=b.ident,
            decision="fixture",
            seq=1,
            tools=[key],
            commands={key: cmd},
            stop_reason="tool_use",
            finished_at=1,
            body_sha256=c.h(self.body),
            client_scope_sha256=scope,
        )
        c.write_once(b.file(1, "body"), self.body)
        for part in ["post", "receipt"]:
            c.put(b.file(1, part), prior)
        b.prev.append(prior)
        self.turns = [
            dict(role="user", content="fixture"),
            dict(
                role="assistant",
                content=[
                    dict(
                        type="tool_use",
                        name="mcp__eda__run",
                        id="call-1",
                        input=dict(command="sample"),
                    )
                ],
            ),
            dict(
                role="user",
                content=[
                    dict(type="tool_result", tool_use_id="call-1", is_error=False)
                ],
            ),
        ]
        self.block = self.turns[-1]["content"][0]

    def request(self):
        return c.enc(dict(metadata=dict(user_id=json.dumps(self.meta))))

    def complete(self, stdout="hello", ack=6):
        """Construct the independent host side before assembling the client POST."""
        r = self.out / "tools" / self.key
        r.mkdir(parents=True)
        c.put(
            r / "running",
            dict(
                seq=1,
                identity=self.book.ident,
                decision="fixture",
                command=c.h(b"sample"),
                tool=self.key,
                started=2,
            ),
        )
        result = dict(exit=7, stdout=stdout, stderr="message")
        trace = c.enc(dict(event="start", timestamp=3, command="sample")) + b"\n"
        trace += c.enc(dict(event="result", timestamp=4, **result)) + b"\n"
        (self.out / "private-tools.jsonl").write_bytes(trace)
        rec = self.out / "recovery"
        rec.mkdir()
        point = c.h(b"snapshot")
        (rec / (point + ".point")).write_bytes(b"snapshot")
        returned = dict(exit=7, stdout=stdout[-60000:], stderr="message")
        c.put(
            r / "completed",
            dict(
                point=point, tool=self.key, detached=False, ack=ack, returned=returned
            ),
        )
        progress = dict(
            tool_key=self.key,
            tools_sha256=c.h(trace),
            outcome=dict(
                exit=7,
                command_hash=c.h(b"sample"),
                result_hash=c.h(("message\n" + stdout).encode()),
            ),
        )
        note = dict(
            identity=dict(self.book.start, image="fixture", context="fixture"),
            progress=progress,
            point=point,
        )
        c.put(rec / "latest.json", note)
        (self.out / "boundaries").mkdir()
        c.put(
            self.out / "boundaries/000001.json",
            dict(
                **note,
                tool=self.key,
                decision="fixture",
                seq=1,
                time=5,
                skipped=[],
                members={},
            ),
        )
        text = json.dumps(returned)
        self.block["content"] = [dict(type="text", text=text)]
        return text

    def verify(self, at=None):
        with guard.session_lock(self.out):
            guard.active(self.book)
            session.verify_client(self.book, self.request())
            return guard.evidence(
                self.book, guard.tool_returns(self.turns, self.book.prev), sent_at=at
            )

    def test_nonzero_result_and_false_substitutions(self):
        self.complete()
        self.assertEqual(self.verify()[0]["exit"], 7)
        for change in [
            dict(is_error=True),
            dict(is_error=0),
            dict(content="idle timeout"),
            dict(content=[dict(type="text", text="ok")]),
            dict(tool_use_id="other"),
        ]:
            with (
                self.subTest(change=change),
                patch.dict(self.block, change),
                self.assertRaises(ValueError),
            ):
                self.verify()

    def test_late_ack(self):
        self.complete(ack=15)
        with self.assertRaisesRegex(ValueError, "late_workpoint"):
            self.verify(at=12)

    def test_queue_and_invalid_session(self):
        (self.out / "queued").mkdir()
        queued = self.out / "queued" / "pending"
        queued.touch()
        with self.assertRaisesRegex(ValueError, "queued"):
            self.verify()
        queued.unlink()
        running = self.out / "tool-active.json"
        running.touch()
        with self.assertRaisesRegex(ValueError, "tool_running"):
            self.verify()
        with guard.session_lock(self.out):
            guard.invalidate(self.book, b"synthetic timeout")
        running.unlink()
        self.book.blocked = False
        self.complete()
        with self.assertRaisesRegex(ValueError, "sealed_session"):
            self.verify()

    def test_session_replacement_and_broken_anchor(self):
        self.complete()
        with patch.dict(self.meta, session_id=str(UUID(int=2, version=4))):
            with self.assertRaisesRegex(ValueError, "client_session_changed"):
                self.verify()
        self.book.file(1, "body").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "client_anchor_changed"):
            self.verify()

    def test_duplicate_fields(self):
        for raw in [
            b'{"metadata":1,"metadata":2}',
            c.enc(dict(metadata=dict(user_id='{"x":1,"x":2}'))),
        ]:
            with self.assertRaisesRegex(ValueError, "duplicate_key"):
                session.verify_client(self.book, raw)

    def test_preview_requires_independent_file(self):
        text = self.complete("a" * 65000)
        name = Path(str(UUID(int=3, version=4))) / "tool-results/call-1.txt"
        ref = "/home/client/.claude/projects/-work/" + name.as_posix()
        self.block["content"] = (
            f"<persisted-output>\nOutput too large ({len(text) / 1024:.1f}KB). Full output saved to: {ref}\n\n"
            f"Preview (first 2KB):\n{text[:2000]}\n...\n</persisted-output>"
        )
        with self.assertRaisesRegex(ValueError, "visible_result_mismatch"):
            self.verify()
        path = self.out / "cli-files" / name
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode())
        self.assertTrue(self.verify()[0]["preview_sha256"])
        self.block["content"] = self.block["content"].replace("call-1.txt", "other.txt")
        with self.assertRaisesRegex(ValueError, "visible_result_mismatch"):
            self.verify()


class Progress(unittest.IsolatedAsyncioTestCase):
    async def test_active_token_only_and_cancel(self):
        for meta in (
            {},
            {"progressToken": False},
            {"progressToken": 0},
            {"progressToken": "fixture"},
        ):
            call = relay.Call(1, dict(id=1, params=dict(_meta=meta)), Mock())
            with patch.object(relay, "emit") as emit:
                call.sent = True
                call.start_wait()
                if call.token is None:
                    self.assertIsNone(call.timer)
                else:
                    for _ in range(2):
                        call.timer.cancel()
                        call.tick()
                    a, b = [x.kwargs["params"] for x in emit.call_args_list]
                    self.assertEqual(a["progressToken"], meta["progressToken"])
                    self.assertGreater(b["progress"], a["progress"])
                count = emit.call_count
                call.cancel()
                call.tick()
                self.assertEqual(emit.call_count, count)
