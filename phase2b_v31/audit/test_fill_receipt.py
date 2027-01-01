"""E CPU synthetic first-step oracle. Uses actual PyTorch AdamW, no model or real input."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import fill_receipt as s

s.init()
torch=s.torch
from safetensors.torch import save_file


def digest(params):
    data=b""
    for name,v in sorted(params.items()):
        header=json.dumps([name,list(v.shape),str(v.dtype)],separators=(",",":"),ensure_ascii=False)
        data+=header.encode()+v.clone().contiguous().numpy().tobytes()
    return hashlib.sha256(data).hexdigest()


def fixture(scale=4.,arm="P0",reuse=False,cold=False):
    rng=torch.Generator().manual_seed(18091)
    params={}
    layers=[]
    for tag,n,m,r in (("mock.z",9,11,3),("mock.q",5,4,2),("mock.n",2,3,2)):
        a=torch.nn.Parameter(torch.randn(r,n,generator=rng))
        b=torch.nn.Parameter(torch.zeros(m,r))
        params[tag+".lora_B"]=b
        params[tag+".lora_A"]=a
        layers.append((a,b,n))
    def snapshot():
        return {k:v.detach().clone() for k,v in params.items()}
    def grad():
        return {k:v.grad.detach().clone() for k,v in params.items()}
    def optimizer():
        return torch.optim.AdamW(params.values(),lr=1e-4,betas=(.9,.999),eps=1e-8,weight_decay=0.)
    def loss():
        return sum(((torch.randn(4,n,generator=rng)@a.T)@b.T).sum() for a,b,n in layers)
    warm=optimizer()
    if not cold:
        loss().backward()
        torch.nn.utils.clip_grad_norm_(list(params.values()),1.)
        warm.step()
        warm.zero_grad(set_to_none=True)
    opt=warm if reuse else optimizer()
    pre=snapshot()
    (loss()*scale).backward()
    raw=grad()
    g=float(torch.nn.utils.clip_grad_norm_(list(params.values()),1.))
    clipped=grad()
    c=float(torch.cat([v.flatten() for v in clipped.values()]).norm())
    opt.step()
    post=snapshot()
    metrics=dict(iteration=1,lr=1e-4,nonfinite=False,preclip=g,postclip=c,before=digest(pre),
                 after=digest(post),counts=dict(sft=1024,teacher_tokens=0,candidate_weight=0))
    dose="targets" if arm=="P0" else "slot_weight"
    blocks=[dict(id=j,accepted=False,send_seq=None,**{dose:0}) for j in (2,4)]
    event=dict(arm=arm,step=1,sft=1024,blocks=blocks,selected=[2,4],metrics=metrics,effective=False,
               redaction_test="PRIVATE_UNIT_SENTINEL")
    return (dict(event=event,scale=2),dict(pre=pre,post=post,grads=dict(preclip=raw,postclip=clipped),
                                           optimizer=opt.state_dict()),copy.deepcopy(post))


class Fill(unittest.TestCase):
    def test_warm_step_and_dense_difference(self):
        for arm in ("P0","O-soft","O-hard"):
            for scale in (4.,1.e-5):
                m,w,x=fixture(scale,arm)
                out=s.calculate(m,w,x)
                self.assertTrue(out["ok"])
                self.assertFalse(out["teacher_effect_assessed"])
                self.assertFalse(out["independent_h100_replay"])
                self.assertEqual(out["parameter_count"],88)
                self.assertGreater(out["a_shift"],0)
                self.assertGreater(out["b_shift"],0)
                self.assertEqual(scale>1,out["preclip"]>1)
                expected=0.
                for a in x:
                    if a.endswith(".lora_A"):
                        b=a[:-1]+"B"
                        new=x[b].double()@x[a].double()
                        old=w["pre"][b].double()@w["pre"][a].double()
                        expected+=float((2*(new-old)).square().sum())
                self.assertAlmostEqual(out["effective_shift"]["total"],math.sqrt(expected),places=14)

    def test_reject_optimizer_reuse_and_cold_start(self):
        with self.assertRaisesRegex(s.Reject,"OPTIMIZER_STEP"):
            s.calculate(*fixture(reuse=True))
        with self.assertRaisesRegex(s.Reject,"ZERO_WARM_START"):
            s.calculate(*fixture(cold=True))

    def test_zero_target_contract(self):
        for arm in ("P0","O-soft","O-hard"):
            m,w,x=fixture(arm=arm)
            for field,val in (("targets",1),("slot_weight",64),("send_seq",111)):
                bad=copy.deepcopy(m)
                bad["event"]["blocks"][0][field]=val
                with self.assertRaises(s.Reject):
                    s.calculate(bad,w,x)
            m["event"]["arm"]="P+"
            with self.assertRaises(s.Reject):
                s.calculate(m,w,x)

    def test_a_gradient_and_moments(self):
        for alter in (lambda w: w["optimizer"]["state"][1]["exp_avg"].neg_(),
                      lambda w: w["optimizer"]["state"][1]["exp_avg_sq"].zero_(),
                      lambda w: w["grads"]["postclip"]["mock.z.lora_A"].neg_()):
            m,w,x=fixture()
            alter(w)
            with self.assertRaises(s.Reject):
                s.calculate(m,w,x)
        for key in ("mock.z.lora_A","mock.z.lora_B"):
            m,w,x=fixture()
            w["post"][key].add_(.01)
            x[key]=w["post"][key].clone()
            m["event"]["metrics"]["after"]=digest(w["post"])
            with self.assertRaisesRegex(s.Reject,"ADAMW_UPDATE"):
                s.calculate(m,w,x)

    def test_fields(self):
        for key,val in (("before","0"*64),("iteration",2),("preclip",.4),("postclip",.7),
                        ("lr",2e-4),("nonfinite",True)):
            m,w,x=fixture()
            m["event"]["metrics"][key]=val
            with self.assertRaises(s.Reject):
                s.calculate(m,w,x)
        for key in ("sft","teacher_tokens","candidate_weight"):
            m,w,x=fixture()
            m["event"]["metrics"]["counts"][key]+=1
            with self.assertRaises(s.Reject):
                s.calculate(m,w,x)

    def test_tensor_integrity(self):
        for edit in (lambda w,x:w["optimizer"]["state"][0]["step"].fill_(2),
                     lambda w,x:w["optimizer"]["state"][0]["exp_avg"].neg_(),
                     lambda w,x:w["optimizer"]["state"][0]["exp_avg_sq"].zero_(),
                     lambda w,x:w["grads"]["postclip"]["mock.z.lora_B"].neg_(),
                     lambda w,x:w["grads"]["preclip"]["mock.z.lora_B"].fill_(float("inf")),
                     lambda w,x:w["pre"]["mock.z.lora_B"].fill_(.1),
                     lambda w,x:x["mock.z.lora_B"].zero_(),
                     lambda w,x:w["post"]["mock.z.lora_B"].zero_()):
            m,w,x=fixture()
            edit(w,x)
            m["event"]["metrics"].update(before=digest(w["pre"]),after=digest(w["post"]))
            with self.assertRaises(s.Reject):
                s.calculate(m,w,x)

    def test_export_and_digest_consistency_cannot_mask_bad_step(self):
        m,w,x=fixture()
        key="mock.z.lora_B"
        w["post"][key][0,0]+=.01
        m["event"]["metrics"]["after"]=digest(w["post"])
        x[key]=w["post"][key].clone()
        with self.assertRaisesRegex(s.Reject,"ADAMW_UPDATE"):
            s.calculate(m,w,x)

    def test_cli(self):
        m,w,x=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            torch.save(w,path/"weights.pt")
            save_file(x,path/"adapter.safetensors")
            m["files"]={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}
            raw=json.dumps(m).encode()
            (path/"meta.json").write_bytes(raw)
            def run(held,status):
                result=subprocess.run([sys.executable,"-B",s.__file__,tmp,"--sha256",held],
                                      timeout=120,capture_output=True)
                self.assertEqual(result.returncode,status)
                self.assertEqual(result.stderr,b"")
                self.assertEqual(len(result.stdout.splitlines()),1)
                self.assertNotIn(b"PRIVATE_UNIT_SENTINEL",result.stdout)
                self.assertNotIn(b"mock.",result.stdout)
                self.assertEqual(json.loads(result.stdout)["ok"],not status)
            run(hashlib.sha256(raw).hexdigest(),0)
            run("0"*64,1)
            with open(path/"weights.pt","ab") as f:
                f.write(b"PRIVATE_UNIT_SENTINEL")
            with self.assertRaises(s.Reject):
                s.verify(tmp,hashlib.sha256(raw).hexdigest())


if __name__=="__main__":
    unittest.main()
