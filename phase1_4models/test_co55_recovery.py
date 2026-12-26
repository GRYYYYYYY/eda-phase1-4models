import asyncio
import base64
import hashlib
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from co55_recovery import checkpoint, control
from co55_recovery.stage import stage

with patch.dict(sys.modules, work_checkpoint=checkpoint):
    from co55_recovery import boundary


class Recovery(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.p = Path(directory.name)
        self.identity = {"attempt": "sample-B", "route": "CO55"}
        self.req = dict(attempt="sample-B", tool=1, point="a" * 64)
        self.account = SimpleNamespace(used=12, slot_used=10, inflight=0)
        self.prior = [dict(tools=["id"], body_sha256="0" * 64)]
        control.write(self.p / "binding.json", self.identity)

    def wait(self):
        return control.boundary(self.p, self.req, "sample-B", self.prior, self.account)

    def test_release_once_after_pause(self):
        control.control(self.p, "pause")
        self.assertTrue(self.wait())
        self.assertTrue(self.wait())
        control.control(self.p, "resume")
        self.assertFalse(self.wait())
        self.assertRaises(FileExistsError, control.control, self.p, "resume")
        self.assertEqual(self.account.used, 12)

    def test_wrong_release(self):
        control.control(self.p, "pause")
        self.assertTrue(self.wait())
        control.write(self.p / "resume-1.json", dict(self.req, attempt="sample-A"))
        self.assertRaises(ValueError, self.wait)

    def test_cannot_resume_closed(self):
        control.control(self.p, "pause")
        self.wait()
        control.write(self.p / "closed.json", {})
        self.assertRaises(ValueError, control.control, self.p, "resume")

    def test_inflight(self):
        self.account.inflight = 1
        self.assertRaises(ValueError, self.wait)

    def test_no_tool_or_sequence_gap(self):
        self.req.update(tool=3)
        self.assertRaises(ValueError, self.wait)
        self.prior[0]["tools"] = ["one", "two", "three"]
        self.assertRaises(ValueError, self.wait)

    def test_retry_different_hash(self):
        self.assertFalse(self.wait())
        self.req.update(point="b" * 64)
        self.assertRaises(ValueError, self.wait)

    def test_cross_session(self):
        raw = checkpoint.pack(self.identity, {}, dict())
        self.assertRaises(
            ValueError,
            checkpoint.unpack,
            raw,
            dict(self.identity, attempt="sample-A"),
            checkpoint.digest(raw),
        )
        self.assertRaises(
            ValueError,
            checkpoint.unpack,
            raw + b" ",
            self.identity,
            checkpoint.digest(raw),
        )

    def test_model_artifact(self):
        files = {"model/cyc.py": b'print("diagnostic")'}
        blob = checkpoint.pack(self.identity, {}, files)
        _, obtained = checkpoint.unpack(blob, self.identity, checkpoint.digest(blob))
        self.assertEqual(files, obtained)
        for name in [
            ".env",
            "../cyc.py",
            "tokens.json",
            "__pycache__/cache.pyc",
            "code.sh",
        ]:
            self.assertRaises(
                ValueError,
                checkpoint.pack,
                self.identity,
                {},
                {"model/" + name: b"bad"},
            )

    def test_forbidden_paths(self):
        for name in [
            "out/../../secret",
            "/tests/x.v",
            "spec/functional.md",
            "out/.env",
            "out/.secret.v",
            "flow/../tools.tcl",
            "out/thing.sh",
            "src/private.key",
        ]:
            self.assertRaises(
                ValueError, checkpoint.pack, self.identity, {}, {name: b"no"}
            )

    def test_too_large(self):
        with patch.object(checkpoint, "LIMIT", 3):
            self.assertRaises(
                ValueError,
                checkpoint.pack,
                self.identity,
                {},
                {"src/design.v": b"1234"},
            )

    def test_failed_write(self):
        ptr = self.p / "latest.json"
        checkpoint.atomic(ptr, b"original")
        with patch.object(checkpoint.os, "fsync", side_effect=OSError):
            self.assertRaises(OSError, checkpoint.atomic, ptr, b"new")
        self.assertEqual(ptr.read_bytes(), b"original")

    def test_generations(self):
        ids = []
        for n in range(4):
            ids.append(
                boundary.save(
                    self.p,
                    self.identity,
                    dict(completed_tools=n),
                    {"src/g.v": str(n).encode()},
                )
            )
        self.assertEqual({f.stem for f in self.p.glob("*.point")}, set(ids[-2:]))
        self.assertEqual(
            json.loads((self.p / "latest.json").read_bytes())["previous"], ids[-2]
        )
        self.assertRaises(
            ValueError,
            boundary.save,
            self.p,
            dict(self.identity, attempt="sample-A"),
            {},
            {},
        )

    def test_live_hook(self):
        async def run():
            p = self.p / "sample-B"
            (p / "trial").mkdir(parents=True)
            meta = dict(
                self.identity,
                run_id="r1-B",
                effort="high",
                canonical_model="m",
                commit="commit",
                input_sha256="h",
            )
            control.write(
                p / "trial/isolation.json",
                dict(actual_image_id="test", context_sha256="context"),
            )
            control.write(p / "start.json", meta)
            (p / "private-tools.jsonl").write_bytes(b"data")

            async def capture(**opts):
                self.assertEqual(opts["user"], "ic_atlas")
                return SimpleNamespace(
                    stdout=json.dumps(
                        {"constraint.sdc": base64.b64encode(b"work").decode()}
                    ),
                    return_code=0,
                )

            task = asyncio.create_task(
                boundary.checkpoint(
                    SimpleNamespace(exec=capture),
                    p,
                    asyncio.get_running_loop().time(),
                    1,
                )
            )
            await asyncio.sleep(0.02)
            marker = p / "recovery/pending.json"
            info = json.loads(marker.read_bytes())
            self.assertFalse(task.done())
            file = p / "recovery" / (info["point"] + ".point")
            self.assertEqual(
                hashlib.sha256(file.read_bytes()).hexdigest(), info["point"]
            )
            self.assertFalse(json.loads(file.read_bytes())["allow_post"])
            marker.unlink()
            await asyncio.wait_for(task, 2)

        asyncio.run(run())

    def test_salvage(self):
        from co55_recovery.rescue import extract

        vm = self.p / "B"
        vm.mkdir()
        (self.p / "active.lock").touch()
        control.write(self.p / "calibration.json", dict(context="design"))
        ident = dict(
            attempt="p1v2-gcd-CO55-r1-B-123456789abc",
            run_id="p1v2-gcd-CO55-r1-B",
            canonical_model="m",
            commit="c",
            effort="high",
            route="CO55",
            input_sha256="prompt",
            context="design",
        )
        control.write(
            vm / "binding.json", dict(mode="B", attempt=ident["attempt"], start=ident)
        )
        raw = checkpoint.pack(
            ident, dict(completed_tools=1, native_session=False), {"tb/t.v": b"v"}
        )
        sha = checkpoint.digest(raw)
        point = vm / "raw/attempts" / ident["attempt"] / "recovery" / (sha + ".point")
        point.parent.mkdir(parents=True)
        checkpoint.atomic(point, raw)
        control.write(
            vm / "boundary-1.json",
            dict(
                attempt=ident["attempt"], point=sha, tool=1, in_flight=0, fixture=False
            ),
        )
        self.assertEqual(extract(self.p, "B", self.p / "ok"), 1)
        self.assertFalse(
            json.loads((self.p / "ok/index.json").read_bytes())["allow_post"]
        )
        point.write_bytes(raw + b" ")
        self.assertRaises(ValueError, extract, self.p, "B", self.p / "bad")
        self.assertFalse((self.p / "bad").exists())

    def test_staging(self):
        from co55_v2.stage import EVIDENCE

        if not (EVIDENCE / "gcd-redo").is_dir():
            self.skipTest("requires the original private baseline")
        stage(self.p / "stage")
        dest = self.p / "stage"
        self.assertFalse((dest / "checked.json").exists())
        self.assertFalse(any((dest / "attempts").iterdir()))
        self.assertIn("await checkpoint(", (dest / "overlay/live.py").read_text())
        self.assertIn("work_control", (dest / "checks.py").read_text())


if __name__ == "__main__":
    unittest.main()
