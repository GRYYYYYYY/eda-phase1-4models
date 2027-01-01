"""Synthetic fixtures only, never use these hooks or tensors for production."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

import torch
from torch import nn

from .student import (Experts,Frozen,Projection,VISIBLE, canonical, digest, fingerprint,
                      serve)
from .slots import active, assemble, encode, uniform
from .online import selection, sample_seed
from .store import load_json, read_tensor
from .run import Recipe, execute, export_adapter, export_steps, path_for
from .replay import replay
from .update import candidate_objectives, causal_sum, optimizer, snapshot, train_step

torch.set_num_threads(1)


def fake_visible(i):
    return dict(dict.fromkeys(VISIBLE,"X"),spec=str(i), public_check="PASS",
                evidence_ref="X", rtl="X")


class Bytes:
    eos_id, pad_id = 256,257

    def __init__(self):
        self.model = self

    def tokenize_segment(self, text, allow_special=False):
        return list(text.encode())

    def apply_chat_template(self, messages, **kwargs):
        return [257]+list(messages[-1]["content"].encode())

    def decode_single_token_bytes(self, i):
        return bytes([i])

    def decode(self, ids):
        return bytes(i for i in ids if i < 256).decode(errors="replace")


class ToyBackbone(nn.Module):
    def __init__(self):
        super().__init__()
        self.table = nn.Embedding(258,16)
        self.linear = nn.Linear(16,16)
        self.requires_grad_(False)
        self.lora_A = nn.Parameter(torch.randn(4,16)*.1)
        self.lora_B = nn.Parameter(torch.zeros(16,4))

    def forward(self,input_ids,use_cache=False):
        x = self.table(input_ids)
        h = self.linear(x) + 2*(x @ self.lora_A.T) @ self.lora_B.T
        return SimpleNamespace(last_hidden_state=h)


class Toy(nn.Module):
    def __init__(self):
        super().__init__()
        torch.manual_seed(18)
        self.model = ToyBackbone()
        self.lm_head = nn.Linear(16,258).requires_grad_(False)

    def forward(self,input_ids,logits_to_keep=1,use_cache=False):
        h=self.model(input_ids).last_hidden_state
        return SimpleNamespace(logits=self.lm_head(h[:,-logits_to_keep:]))


class Fixture:
    def __init__(self):
        self.t = Bytes()
        self.rows = [dict(id=i,kind="edit" if i>=4 else "hold", visible=fake_visible(i)) for i in range(8)]
        self.bank = {i:encode(self.t,fake_visible(i),dict(action="EDIT",evidence_ref="X",
                     path="dut.sv",diff="z"*283),2048) for i in range(4)}
        self.calls, self.local, self.extras, self.seq, self.lookup = [],[],[],[],[]
        self.fail_after_send = False
        self.hooks = dict(verify=self.verify,ask=self.ask,privileged=self.private,
                          score=self.score,select=self.select)

    def step(self,n,online):
        return [(i,j) for i,r in self.bank.items() for j in r["positions"][:256]],self.rows if online else []

    def verify(self,row,action):
        if isinstance(action,str):
            action = json.loads(action)
        v = row["visible"]
        if action["action"]=="CHECK":
            v = dict(v,check_detail="Y")
        return dict(valid=True, passed=True, reason="ok",unsafe=False,receipt=1,visible=v)

    def sampler(self,m,t,p,seed,cap,limit):
        text = t.decode(p[1:])
        if "Give a single" in text:
            action = dict(action="HOLD",evidence_ref="X")
        elif "check_detail" not in text:
            action = dict(action="CHECK",tool="check",args=[],evidence_ref="X")
        else:
            is_alt = any(seed==sample_seed(dict(seed=17,step=step),i,1,1)
                         for step in range(1,9) for i in range(8))
            action = dict(action="SUBMIT" if is_alt else "HOLD",evidence_ref="X")
        raw = canonical(action)
        ids = list(raw.encode())
        return dict(text=raw, tokens=len(ids)+1, output_ids=ids, entropies=[.25]*len(ids),
                    prefix_sha256=digest(p),seed=seed)

    def select(self,event):
        assert len(event["visits"]) in (0,8)
        self.seq.append(event)
        return len(self.seq)*100

    def ask(self,request):
        i=request["id"]
        assert self.seq and i in self.seq[-1]["selected"]
        assert request["visible"]["check_detail"]=="Y"
        if request["recover_only"]:
            self.lookup.append(i)
        else:
            self.calls.append(i)
        if self.fail_after_send:
            self.fail_after_send=False
            raise InterruptedError("synthetic interruption")
        return dict(status="ok", event_id=str(i), action=dict(action="SUBMIT",evidence_ref="X"),
                    send_seq=request["selection_seq"]+1+i,paid_cny="0",pending_upper_cny="0")

    def private(self,row):
        self.extras.append(row["id"])
        return dict(first_mismatch="P_CANARY_TEST")

    def score(self,groups):
        assert not torch.is_grad_enabled() and self.seq
        self.local.append([g["id"] for g in groups])
        return [dict(id=g["id"],candidates=g["candidates"],z=[-.1,-.8],tokens=50,receipt="synth")
                for g in groups]


def recipe(arm,m):
    return Recipe("fixture",arm,17,"probe",4,"a"*64,"b"*64,fingerprint(snapshot(m)),
                  "B16" if arm=="B16-K" else "Q4","deepseek-flash" if arm in
                  {"W3","W4-K","W4-R","B16-K"} else None)


class Tests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.fix = Fixture()
        self.m = Toy()
        self.origin = snapshot(self.m)

    def execute(self,r,n=1):
        return execute(self.m,self.fix.t,r,self.origin,self.fix.hooks,self.fix,self.root,n,
                       sampler=self.fix.sampler)

    def test_tie_and_positions(self):
        plan,_ = self.fix.step(1,True)
        key = dict(seed=17,step=1,arm="W4-K")
        event=selection(key,[dict(score=.5,state_sha256=digest(i)) for i in range(8)],plan)
        self.assertEqual(event["selected"],[0,4])
        self.assertEqual(uniform(list(range(128))), list(range(1,128,2)))
        slots,_=assemble(self.fix.bank,plan,"W4-R",[3,7],{3:self.fix.bank[1],7:dict(status="reject")})
        got=[(r["source"],j) for r in slots if r["tag"]=="S" for j in r["use"]]
        self.assertEqual(got,plan[:512]+plan[576:])
        with self.assertRaises(ValueError):
            assemble(self.fix.bank,plan,"W4-K",[0,1],{0:{},1:{}})

    def test_shift(self):
        r=self.fix.bank[0]
        idx = r["positions"][:80]
        actual=causal_sum(self.m,r,idx)
        y=torch.tensor(r["ids"])
        h=self.m.model(y[None]).last_hidden_state
        logits=self.m.lm_head(h)[0].float()
        expected=-sum(logits[i-1].log_softmax(0)[y[i]] for i in idx)
        torch.testing.assert_close(actual,expected)
        with self.assertRaises(ValueError):
            causal_sum(self.m,r,[r["prompt_len"]-1])

    def test_branch_updates(self):
        for arm in ("W2+","W3","W4-R","W4-K","B16-K","O-soft","O-hard","P+","P0"):
            with self.subTest(arm=arm):
                self.m=Toy()
                self.fix=Fixture()
                r=recipe(arm,self.m)
                result=self.execute(r)
                e=result["events"][0]
                self.assertNotEqual(e["policy_before"],e["policy_after"])
                self.assertEqual(e["transitions"],0 if arm=="W2+" else 8)
                self.assertEqual(len(self.fix.calls),{"W3":8,"W4-R":2,"W4-K":2,"B16-K":2}.get(arm,0))
                self.assertEqual(len(self.fix.local),int(arm.startswith("O-")))
                self.assertEqual(len(self.fix.extras),2 if arm=="P+" else 0)
                self.assertLessEqual(e["metrics"]["postclip"],1.00001)
                counts=e["metrics"]["counts"]
                self.assertEqual(sum(counts.values()),1024)
                if arm.startswith("O-"):
                    self.assertEqual(counts,dict(sft=896,teacher_tokens=0,candidate_weight=128))
                path=self.root/"checkpoints"/path_for(r)/"audit"/"1.pt"
                report=replay(self.m,path,e["audit_sha256"],result["bind"],1e-10)
                self.assertEqual(report["verdict"],"UNPROVEN" if arm=="W2+" else "ABOVE_NOISE")
                self.assertEqual(report["gradient_noise"],0.)
                self.assertEqual(report["saved_effective_error"],0.)
                self.assertNotIn(b"P_CANARY_TEST",path.read_bytes())
                self.assertEqual(len(export_adapter(self.root,r,1)),64)

    def test_interruption(self):
        r=recipe("W4-K",self.m)
        self.fix.fail_after_send=True
        with self.assertRaises(InterruptedError):
            self.execute(r)
        self.m=Toy()
        result=self.execute(r)
        self.assertEqual(self.fix.calls,[0,4])
        self.assertEqual(self.fix.lookup,[0])
        self.assertEqual(self.execute(r),result)
        self.assertEqual(self.fix.calls,[0,4])
        result=self.execute(r,2)
        self.assertEqual(result["events"][0]["policy_after"],result["events"][1]["policy_before"])
        self.assertEqual(result["events"][1]["metrics"]["iteration"],2)
        folder=self.root/"checkpoints"/path_for(r)
        first=load_json(folder/"previous.json")
        self.assertEqual(read_tensor(folder/first["file"],first["sha256"])["step"],1)
        with (folder/result["file"]).open("ab") as f:
            f.write(b"bad")
        with self.assertRaises(ValueError):
            self.execute(r,2)
        self.assertEqual(len(self.fix.calls),4)

    def test_candidate_kl(self):
        z=torch.tensor([-.8,-.7,-.9],requires_grad=True)
        q=torch.tensor([-.2,-.2,-.8],requires_grad=True)
        soft,hard,target,logp=candidate_objectives(z,q)
        torch.testing.assert_close(hard,-logp[0])
        soft.backward()
        torch.testing.assert_close(z.grad,z.detach().softmax(0)-q.detach().softmax(0))
        self.assertIsNone(q.grad)

    def test_local_entry_and_export(self):
        r=replace(recipe("W2+",self.m),phase="train",steps=8,local_only=True)
        self.assertEqual(self.execute(r,8)["step"],8)
        with self.assertRaises(ValueError):
            replace(r,arm="W3",teacher="deepseek-v4-pro").validate()
        with self.assertRaises(ValueError):
            export_steps(self.root,[r])
        from . import matrix_check as checker
        recipes=[]
        for arm in ("W2+","W3","W4-R","W4-K"):
            self.m=Toy()
            r=replace(recipe(arm,self.m),batch="matrix",phase="train",steps=32,tau=10)
            self.execute(r)
            recipes.append(r)
        export_steps(self.root,recipes)
        for line in (self.root/"train/steps.jsonl").read_text().splitlines():
            checker.validate(json.loads(line),"deepseek-flash")

    def test_opaque_wire(self):
        q=dict(id="1"*32,visible=fake_visible(0),max_new_tokens=20,seed=17,do_sample=False)
        out=[]
        serve([canonical(q)],out.append,lambda q:dict(text="?",tokens=2))
        self.assertEqual([x["teacher_requests"] for x in out],[0,0])
        self.assertEqual(out[1]["text"],"?")
        q["visible"]["secret"]=True
        with self.assertRaises(ValueError):
            serve([canonical(q)],out.append,lambda q:{})


class ModelTests(unittest.TestCase):
    def test_expert_gradients(self):
        torch.manual_seed(20)
        for precision in ("Q4","Q8","B16"):
            a=Frozen(torch.randn(4,128,64,dtype=torch.bfloat16)*.1,precision)
            b=Frozen(torch.randn(4,64,64,dtype=torch.bfloat16)*.1,precision)
            e=Experts(a,b)
            proj=Projection(torch.randn(64,64,dtype=torch.bfloat16)*.1,precision,True)
            for n in (1,7):
                x=torch.randn(n,64,dtype=torch.bfloat16,requires_grad=True)
                idx=torch.tensor([[2,1]]*n)
                w=torch.ones(n,2,dtype=torch.bfloat16,requires_grad=True)
                y=e(proj(x),idx,w)
                y.float().square().mean().backward()
                self.assertGreater(x.grad.norm(),0.)
                self.assertGreater(w.grad.norm(),0.)
                self.assertGreater(proj.lora_B.grad.norm(),0.)
                self.assertTrue(all(not p.requires_grad for p in e.buffers()))
                torch.testing.assert_close(a.unpack(idx[0]),a.unpack()[idx[0]])


if __name__=="__main__":
    unittest.main()
