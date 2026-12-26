"""Offline contract tests. No container start, model client or private solution."""

import json
import os
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

import compare
import snapshot
from controls import delta, gcd_guard, get_stats

HERE = Path(__file__).resolve().parent


class Checks(unittest.TestCase):
    def test_same_dockerfile(self):
        cfg = json.loads((HERE.parent / "docker0_check/inputs.json").read_text())
        self.assertEqual(cfg["context"]["Dockerfile"], gcd_guard.DOCKERFILE)
        self.assertEqual(
            {k[5:]: v for k, v in cfg["context"].items() if k.startswith("spec/")}, gcd_guard.INPUTS
        )
        self.assertEqual(len(gcd_guard.INPUTS), 3)

    def test_sample(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            (path / "cpu.stat").write_text("usage_usec 7000000\n")
            (path / "memory.current").write_text("1024\n")
            (path / "io.stat").write_text("254:1 rbytes=3 wbytes=7\n254:2 rbytes=9 wbytes=11\n")
            before = get_stats(path)
            self.assertEqual(before, dict(cpu_s=7.0, memory_B=1024, rbytes=12, wbytes=18))
            after = dict(cpu_s=8.2, memory_B=2048, rbytes=15, wbytes=26)
            self.assertEqual(
                delta([(1, before), (1.75, after)]),
                dict(
                    cpu_s=1.2, peak_memory_B=2048, rbytes=3, wbytes=8, sample_count=2, span_s=0.75
                ),
            )
            self.assertEqual(delta([(1, before)]), {})
            (path / "io.stat").unlink()
            self.assertIsNone(get_stats(path)["wbytes"])

    def test_missing_evidence_rejected(self):
        with self.assertRaises(AssertionError):
            compare.validate([], "native")
        with tempfile.TemporaryDirectory() as d:
            t = Path(d)
            (t / "FINAL_SHA256SUMS").write_text("0" * 64 + "  workspace.json\n")
            (t / "workspace.json").write_text("{}")
            with self.assertRaises(AssertionError):
                snapshot.freeze(t, t / "inside")
            with self.assertRaises(AssertionError):
                snapshot.freeze(t, t.parent / "unused")
            self.assertFalse((t / "inside").exists())
            (t / "unsafe.jsonl").write_text('{"secret":"never publish"}\n')
            with self.assertRaises(AssertionError):
                list(compare.read(t / "unsafe.jsonl"))

    def test_scripts(self):
        for f in [*HERE.glob("*.sh"), *HERE.glob("flow/*.sh")]:
            sp.run(["bash", "-n", f], check=True)
        for f in [*HERE.glob("*.py"), *HERE.glob("flow/*.py")]:
            compile(f.read_bytes(), f.name, "exec")

    @unittest.skipUnless(os.environ.get("GCD_ENV"), "needs pinned environment")
    def test_exact_patch(self):
        source = Path(os.environ["GCD_ENV"])
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            env = d / "environment"
            guard = gcd_guard.stage_environment(source, env)
            sp.run(
                ["patch", "-Rp1", "-i", HERE.parent / "docker0_check/spec_fix.patch"],
                cwd=d,
                check=True,
            )
            self.assertEqual(
                (env / "Dockerfile").read_bytes(), (source / "Dockerfile").read_bytes()
            )
            self.assertEqual(
                guard["candidate"],
                "c8496b4082898f09f228da8efbdac8fea26734ffb5fac6b4f72fc2f63f6e6602",
            )
            (env / "spec/interface.md").write_text("invalid")
            with self.assertRaises(ValueError):
                gcd_guard.stage_environment(env, d / "other")


if __name__ == "__main__":
    unittest.main()
