"""Offline wiring regression using a temporary experiment directory."""
from dataclasses import replace
import contextlib
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .. import run, store
from ..student import checksum, digest
from ..test_cpu import Fixture, Toy
from ..test_live import manifest
from ..update import snapshot
from . import Plan, Post
from .plan import B16, MAIN

SEAL = "2"*64
PLAN = Plan("trial", "1"*64, "deepseek-flash", 32, 7.25, b16=True)
LOCAL = Plan("solo", "3"*64, None, 8, None, o_steps=8, p_steps=8, local_only=True)


class Synthetic(Post):
    """Replace the GPU boundary and course source only. Use the genuine update and storage."""
    def _guard_inputs(self, phase):
        pass

    def _start(self, recipe, origin, hooks, stop_at, started_ns):
        fake = self.fake
        cursor = self.root/"checkpoints"/run.path_for(recipe)/"commit.json"
        step = store.load_json(cursor)["step"] if cursor.exists() else 0
        start = store.load_json(cursor)["started_ns"] if cursor.exists() else started_ns
        ticks = iter(range(step+1, recipe.steps+1))
        clock = SimpleNamespace(time_ns=lambda: start+next(ticks)*10**9)
        with patch.object(store, "time", clock):
            return run.execute(self.m, self.t, recipe, origin, hooks, fake, self.root,
                               stop_at, started_ns, fake.sampler)


class Cases(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = Fixture()
        self.sequence = 0
        self.selections = {}
        self.recover = False
        self.sent = set()
        self.fail_next = False

    def select(self, event):
        from ..guard import verify
        verify(event)
        self.sequence += 1
        self.selections[self.sequence] = event
        return self.sequence

    def ask(self, request):
        selected = self.selections[request["selection_seq"]]
        self.assertIn(request["id"], selected["selected"])
        self.assertEqual(selected["key"], request["key"])
        key = digest([request["key"],request["id"]])
        if not request["recover_only"]:
            self.assertNotIn(key, self.sent)
            self.sent.add(key)
            self.sequence += 1
            if self.fail_next:
                self.fail_next = False
                raise InterruptedError("synthetic interruption")
        else:
            self.assertIn(key, self.sent)
            self.recover = True
        return dict(status="ok", action=dict(action="SUBMIT",evidence_ref="X"),
                    send_seq=self.sequence, event_id=key, paid_cny="0", pending_upper_cny="0")

    def worker(self, plan=PLAN, precision="Q4", cls=Synthetic):
        w=cls(plan,gpfs=self.root,manifest=manifest(precision),select=self.select,
              verify=self.fake.verify, ask=self.ask, score=self.score, privileged=self.fake.private)
        if cls is Synthetic:
            w.fake = self.fake
            w.t = self.fake.t
            w.m = Toy()
            w.m.base_sha256 = w.base
            w.clean = snapshot(w.m)
        return w

    def score(self, groups):
        return [dict(id=g["id"],candidates=g["candidates"],z=[-.1,-.8],tokens=50,receipt="synth")
                for g in groups]

    def bind(self, w, s0):
        w.bind(SEAL, s0["s0_sha256"])
        return w

    def test_matrix(self):
        w=self.worker()
        part=w.warmup(stop_at=3)
        self.assertFalse(part["complete"])
        self.assertFalse((w.work/"s0.json").exists())
        w=self.worker()
        origin=w.warmup()
        self.assertTrue(origin["complete"])
        self.assertEqual(origin["step"],32)
        self.assertEqual(len(self.sent),0)
        with self.assertRaises(ValueError):
            w.train("W3")
        with self.assertRaises(ValueError):
            w.bind(SEAL, "0"*64)
        self.bind(w,origin)
        with self.assertRaises(ValueError):
            w.bind("4"*64,origin["s0_sha256"])
        with self.assertRaises(ValueError):
            self.worker(replace(PLAN,teacher="deepseek-v4-pro")).bind(SEAL,origin["s0_sha256"])
        with self.assertRaises(ValueError):
            w.train(B16)
        for arm in MAIN:
            if arm=="W4-K":
                self.fail_next=True
                with self.assertRaises(InterruptedError):
                    w.train(arm,stop_at=1)
                w=self.bind(self.worker(),origin)
            final=w.train(arm)
            self.assertTrue(final["complete"])
            self.assertEqual(final["tau_step"],7)
            self.assertEqual(final["audit_steps"][:1],[1])
            self.assertEqual(w.export_adapter(arm,at_tau=True)["step"],7)
            self.assertEqual(w.recipe(arm).origin_sha256,origin["s0_sha256"])
        self.assertTrue(self.recover)
        self.assertEqual(len(self.sent),32*12)
        b=self.bind(self.worker(precision="B16"),origin)
        self.assertEqual(b.recipe(B16).origin_sha256,w.recipe("W4-K").origin_sha256)
        self.assertNotEqual(b.recipe(B16).base_sha256,w.recipe("W4-K").base_sha256)
        self.assertEqual(b.train(B16)["sent"],16)
        summary=w.export_node("2B.1")
        self.assertEqual(summary["missing_tau"],0)
        self.assertEqual(summary["matrix_rows"],128)
        self.assertEqual(summary,w.export_node("2B.1"))
        self.assertEqual(w.export_node("2B.2")["matrix_sha256"],summary["matrix_sha256"])
        from .. import matrix_check as kit
        with contextlib.redirect_stdout(io.StringIO()):
            stats=kit.audit(self.root/"train"/"steps.jsonl",SEAL,[17],32,PLAN.teacher)
        self.assertEqual(stats[0],128)
        self.assertEqual(stats[-1],384)
        prior=len(self.sent)
        self.assertEqual(w.train("W4-K")["step"],32)
        self.assertEqual(len(self.sent),prior)
        index=store.load_json(self.root/summary["manifest"])
        self.assertEqual(index["sent_blocks"],400)
        path=self.root/index["endpoints"][1]["terminal"]["path"]
        with path.open("ab") as f:
            f.write(b"x")
        from safetensors import SafetensorError
        with self.assertRaises((SafetensorError, ValueError)):
            w.export_adapter("W2+")

    def test_local(self):
        w=self.worker(LOCAL)
        s0=w.warmup()
        protocol=self.root/"fixture.json"
        store.save_json(protocol,{"s0":s0["s0_sha256"]})
        with self.assertRaises(ValueError):
            w.bind(SEAL,s0["s0_sha256"],protocol_path=protocol)
        w.bind(checksum(protocol),s0["s0_sha256"],protocol_path=protocol)
        for arm in ("W2+","P+","P0","O-soft","O-hard"):
            done=w.train(arm)
            self.assertEqual(done["step"],8)
            self.assertEqual(done["sent"],0)
        with self.assertRaises(ValueError):
            w.train("W3")
        self.assertFalse(self.sent)
        self.assertEqual(w.export_node("2B.1")["matrix_rows"],0)
        self.assertFalse((self.root/"train/steps.jsonl").exists())
        self.assertEqual(len(self.fake.extras),16)

    def test_extension_and_missing_tau(self):
        plan=replace(PLAN,p_steps=32,tau_seconds=.01,b16=False)
        w=self.worker(plan)
        s0=w.warmup()
        self.bind(w,s0)
        self.assertIsNone(w.train("W2+")["tau_step"])
        self.assertIsNone(w.export_adapter("W2+",at_tau=True))
        self.assertFalse(w.train("P0",stop_at=8)["complete"])
        pinned=w.export_adapter("P0",step=8)
        w=self.bind(self.worker(plan),s0)
        self.assertEqual(w.train("P0")["step"],32)
        self.assertEqual(w.export_adapter("P0",step=8),pinned)
        with self.assertRaises(ValueError):
            w.train("P0",stop_at=8)
        with self.assertRaises((ValueError,FileNotFoundError)):
            w.export_node("2B.1")
        self.assertFalse((w.work/"2B.1.json").exists())

    def test_stage_boundaries(self):
        w=self.worker()
        standalone=PLAN.recipe("S0",17,w.low,"f"*64)
        hooks=w._hooks(standalone)
        self.assertEqual(set(hooks),{"select","verify"})
        with self.assertRaises(RuntimeError):
            hooks["verify"](None,None)
        with self.assertRaises(ValueError):
            Post._start(w,standalone,w.clean,hooks,None,1)
        self.assertFalse(self.sent)
        self.assertEqual(len(self.selections),0)

    def test_guards(self):
        for overrides in (dict(steps=8),dict(seeds=(17,29,43)),dict(tau_seconds=0),dict(p_steps=12),
                          dict(teacher=None),dict(precision="B16"),dict(batch="..")):
            with self.assertRaises(ValueError):
                replace(PLAN,**overrides)
        for steps in (32,64,128):
            seeds=(17,) if steps<128 else (17,29,43)
            plan=replace(PLAN,steps=steps,seeds=seeds,p_steps=32,o_steps=8)
            arms=list(plan.targets("2B.2"))
            self.assertEqual(len(arms),6+len(seeds)*4)
            for arm,seed,n in arms:
                r=plan.recipe(arm,seed,"a"*64,"b"*64,SEAL)
                self.assertEqual(n,r.steps)
                if seed!=17:
                    self.assertIn(arm,MAIN)
            self.assertEqual(len(list(plan.targets("2B.1"))),10)
        with self.assertRaises(ValueError):
            self.worker(LOCAL,"B16")
        with self.assertRaises(ValueError):
            self.worker(cls=Post).warmup()


if __name__ == "__main__":
    unittest.main()
