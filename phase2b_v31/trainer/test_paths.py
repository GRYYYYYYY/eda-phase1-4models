"""Failure, disjoint development and checkpoint tests using synthetic rows only."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from .development import calibration, leak_probe, precision_actions, action_comparison
from .online import Visits
from .run import Recipe, execute, export_adapter
from .slots import assemble
from .store import Store, load_json, read_tensor
from .student import digest, fingerprint
from .test_cpu import Toy, Fixture, fake_visible, recipe
from .update import optimizer, snapshot, train_step
from .replay import replay


class Paths(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.m=Toy()
        self.f=Fixture()
        self.engine=Visits(self.m,self.f.t,self.f.verify,2048,512,self.f.sampler)

    def test_calibration_commitment(self):
        ids=list(range(96))
        dev={i:dict(id=i,visible=fake_visible(i),partition="dev",project=i%4,
                    kind=("edit" if i<48 else "hold" if i<72 else "rebuild")) for i in ids}
        args=(self.m,self.f.t,dev,ids,digest(ids),self.root,"x",self.f.verify)
        out=calibration(*args,sampler=self.f.sampler)
        self.assertEqual(out,calibration(*args,sampler=None))
        with self.assertRaises(ValueError):
            calibration(self.m,self.f.t,dev,list(reversed(ids)),digest(ids),
                        self.root,"x",self.f.verify,sampler=None)

    def test_privacy_and_precision(self):
        key=recipe("P+",self.m).key(1,"x")
        rows=[dict(x,partition="numeric") for x in self.f.rows]
        a=precision_actions(self.engine,key,rows)
        self.assertEqual(action_comparison(a,a),dict(flips=0,sites=8,top_overlap=2))
        sites=[self.engine.visit(key,i,dict(rows[i],partition="probe"),self.root) for i in (0,4)]
        check=leak_probe(self.engine,key,sites,[1,2])
        self.assertTrue(all(check["ordinary_unchanged"]))
        self.assertFalse(any(b"P_CANARY_" in p.read_bytes() for p in self.root.glob("*.json")))

    def test_s0_and_fork(self):
        origin=snapshot(self.m)
        r=replace(recipe("W2+",self.m),phase="probe_warmup",arm="S0",steps=1)
        result=execute(self.m,self.f.t,r,origin,self.f.hooks,self.f,self.root,sampler=self.f.sampler)
        anchor=snapshot(self.m)
        self.assertEqual(result["fingerprint"],fingerprint(anchor))
        for arm in ("W4-K","W3"):
            r=replace(recipe(arm,self.m),origin_sha256=fingerprint(anchor))
            event=execute(self.m,self.f.t,r,anchor,self.f.hooks,self.f,self.root,1,sampler=self.f.sampler)
            self.assertEqual(event["events"][0]["metrics"]["iteration"],1)
            self.assertEqual(event["events"][0]["metrics"]["before"],fingerprint(anchor))
        with self.assertRaises(ValueError):
            execute(self.m,self.f.t,r,origin,self.f.hooks,self.f,self.root,1,sampler=self.f.sampler)

    def test_unknown_receipt_and_moments(self):
        def unknown(q):
            return dict(event_id=str(q["id"]),send_seq=None,status="unsent",action=None,
                        paid_cny="0",pending_upper_cny="0")
        self.f.hooks["ask"]=unknown
        r=recipe("W4-R",self.m)
        out=execute(self.m,self.f.t,r,snapshot(self.m),self.f.hooks,self.f,self.root,2,sampler=self.f.sampler)
        self.assertEqual(out["events"][1]["sft"],1024)
        from .run import path_for
        path=self.root/"checkpoints"/path_for(r)/"audit"/"2.pt"
        report=replay(self.m,path,out["events"][1]["audit_sha256"],out["bind"],1e-10)
        self.assertEqual(report["verdict"],"UNPROVEN")
        self.assertEqual(report["saved_gradient_error"],0.)

    def test_tau_pinned(self):
        store=Store(self.root,"x",1_000_000_000)
        opt=optimizer(self.m)
        head=store.commit(self.m,opt,None)
        with patch("trainer.store.time.time_ns",side_effect=[2_000_000_000,4_000_000_000,5_000_000_000]):
            for n in range(1,4):
                plan,_=self.f.step(n,False)
                micro,_=assemble(self.f.bank,plan,"W2+",[],{})
                train_step(self.m,opt,micro)
                head=store.commit(self.m,opt,head,dict(step=n),tau=2.)
        self.assertEqual(head["tau_step"],1)
        obj=read_tensor(self.root/"verified/1.pt",head["events"][0]["checkpoint_sha256"])
        self.assertEqual(obj["step"],1)
