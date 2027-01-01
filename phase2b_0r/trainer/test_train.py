"""Small CPU proofs. No original outputs, worker, disk checkpoints, or teacher calls."""
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
import torch
from torch import nn
from torch.nn import functional as F

from . import batch, step
from .alloc import allocate, layout
from .targets import FLAGS,VISIBLE,active,bank,canonical,check,digest,encode,label

torch.set_num_threads(1)


class Bytes:
    eos_id,pad_id,n_words=256,257,258
    @property
    def model(self): return self
    def tokenize_segment(self,text,allow_special=False): return list(text.encode())
    def decode_single_token_bytes(self,i): return bytes([i])
    def decode(self,ids): return bytes(ids).decode()
    def apply_chat_template(self,messages,**kw):
        return [257]+list(messages[-1]["content"].encode())


class Tiny(nn.Module):
    def __init__(self):
        super().__init__()
        self.embedding=nn.Embedding(258,16).requires_grad_(False)
        self.lora_A=nn.Parameter(torch.randn(4,16)*.1)
        self.lora_B=nn.Parameter(torch.randn(16,4)*.1)
    def forward(self,input_ids,use_cache):
        x=self.embedding(input_ids)
        return NS(last_hidden_state=x+2*(x@self.lora_A.T)@self.lora_B.T)


class Student(nn.Module):
    def __init__(self):
        super().__init__()
        torch.manual_seed(8)
        self.model=Tiny()
        self.lm_head=nn.Linear(16,258).requires_grad_(False)


def target(i,verb="HOLD",length=8):
    v=dict(dict.fromkeys(VISIBLE,"X"),evidence_ref="x"*length,spec=str(i),public_check="PASS")
    a=dict(action=verb,evidence_ref=v["evidence_ref"])
    if verb=="EDIT":
        a.update(path="dut.sv",diff="z"*260+"换\n")
    if verb=="CHECK":
        a.update(tool="check",args=[])
    passed=verb!="CHECK"
    flags=("valid verified safe receipt_ok state_match evidence_match replayable "+FLAGS[verb]).split()
    verdict=dict(dict.fromkeys(flags,True),unsafe=False,action=verb,passed=passed)
    r=dict(state_sha256=digest(v),action_sha256=digest(a),action=verb,parsed=True,passed=passed,
           unsafe=False,submitted=verb=="SUBMIT",eligible=True,valid=True,verdict=verdict,
           receipt_sha256=digest(["A",i]))
    return dict(visible=v,raw=canonical(a),result=r)


def scope(arm,group="pilot"):
    return dict(batch="synthetic",arm=arm,group=group,seed=17,steps=8 if group=="pilot" else 32,
                protocol_sha256=digest("test"),s0=digest("start"),model=None if arm=="A" else digest("route"))


def packet(s,n=1,prior=None):
    arm=s["arm"]
    sampler={"B":None,"C":s["s0"],"D":prior or s["s0"],"E":prior or s["s0"]}[arm]
    indices=[0,1] if arm=="B" else [2,7]
    visits=[] if arm=="B" else [dict(state=digest([n,i])) for i in range(8)]
    slots=[]
    for i,index in enumerate(indices):
        row=target([arm,n,i],"SUBMIT" if arm=="B" else "EDIT" if i else "HOLD")
        if arm!="B":
            visits[index]["state"]=digest(row["visible"])
        slots.append(dict(slot=f'{s["group"]}.{s["seed"]}.{arm}.{n}.{i}',id=index,
            teacher_seq=10*n+1+i,source="deepseek_official_api",receipt_sha256=digest([arm,n,i]),
            sent=True,unsafe=False,corrected=False,episode=digest(["episode",n,i]) if arm=="B" else None,
            turn=1 if arm=="B" else None,terminal=True if arm=="B" else None,
            success=True if arm=="B" else None,target=row))
    return dict(bind=digest(s),step=n,sampler=sampler,selection_seq=n*10,
                indices=indices,visits=visits,slots=slots)


class Training(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=Bytes()
        cls.bank=bank(cls.t,{str(i):target(i,"EDIT") for i in range(4)},lambda _:True)
        cls.plan=[(k,j) for k,r in cls.bank.items() for j in r["positions"][:256]]

    def make(self,s,**kwargs):
        return batch.prepare(self.t,s,kwargs.pop("history",[]),self.plan,self.bank,**kwargs)

    def prepared(self,arm):
        s=scope(arm)
        if arm in ("B","C"):
            archive=batch.freeze(s,[packet(s,n) for n in range(1,9)],lambda *_:True)
            return self.make(s,offline=archive,seal=digest(archive))
        if arm=="A":
            return self.make(s)
        return self.make(s,packet=packet(s),verify=lambda *_:True)

    def test_all_arms_actual_tensor_step(self):
        for arm in "ABCDE":
            with self.subTest(arm=arm):
                x=self.prepared(arm)
                m=Student()
                before=step.fingerprint(step.params(m))
                opt=step.optimizer(m)
                out=step.update(m,opt,x,digest(x),before)
                y=out["metrics"]
                self.assertNotEqual(before,y["after"])
                self.assertEqual(y["iteration"],1)
                self.assertEqual(y["counts"]["sft"]+y["counts"]["teacher_tokens"],1024)
                self.assertEqual(y["teacher_grad"]==0,arm=="A")
                self.assertTrue(all(int(z["step"])==1 for z in opt.state.values()))
                self.assertLessEqual(y["postclip"],1.00001)
                if arm=="A":
                    self.assertEqual(x["sft"],1024)
                    self.assertRaises(ValueError,step.replay,m,opt,x,out,1e-9)

    def test_teacher_ablated_replay_and_resume(self):
        s=scope("D")
        x=self.prepared("D")
        m=Student()
        opt=step.optimizer(m)
        out=step.update(m,opt,x,digest(x),step.fingerprint(step.params(m)))
        after=out["metrics"]["after"]
        replay=step.replay(m,opt,x,out,1e-9)
        self.assertEqual(replay["verdict"],"ABOVE_NOISE")
        self.assertEqual(replay["saved_gradient_error"],0)
        self.assertEqual(replay["saved_effective_error"],0)
        self.assertEqual(step.fingerprint(step.params(m)),after)
        for run in replay["runs"]:
            self.assertEqual(run["metrics"]["counts"],dict(sft=948,teacher_tokens=76))
        self.assertEqual(replay["runs"][2]["metrics"]["teacher_grad"],0)
        self.assertEqual(step.norm(step.diff(replay["runs"][2]["grads"]["preclip"],out["grads"]["sft"])),0)
        history=[batch.commit_record(x,digest(x),after,13)]
        self.assertEqual(batch.cursor(s,history)["spent"],76)
        p=packet(s,2,after)
        second=self.make(s,history=history,packet=p,verify=lambda *_:True)
        self.assertEqual(second["spent"],76)
        y=step.update(m,opt,second,digest(second),after)
        self.assertEqual(y["metrics"]["iteration"],2)
        step.restore(m,opt,out["post"])
        z=step.update(m,opt,second,digest(second),after)
        self.assertEqual(z["metrics"]["after"],y["metrics"]["after"])
        self.assertRaises(ValueError,self.make,s,history=history,packet=packet(s,2),verify=lambda *_:True)
        self.assertRaises(ValueError,batch.cursor,scope("E"),history)
        self.assertRaises(ValueError,batch.cursor,s,[dict(history[0],k=78)])

    def test_offline_complete_before_update(self):
        s=scope("B")
        packets=[packet(s,n) for n in range(1,9)]
        first,second=[p["slots"][0] for p in packets[:2]]
        first.update(terminal=False,success=False,target=target("start"))
        second.update(episode=first["episode"],turn=2,success=False,target=None)
        archive=batch.freeze(s,packets,lambda *_:True)
        key=digest(archive)
        x=self.make(s,offline=archive,seal=key)
        self.assertEqual(x["slots"][0]["m"],0)
        self.assertRaises(ValueError,batch.commit_record,x,digest(x),digest("after"),20)
        history=[batch.commit_record(x,digest(x),digest("after"),83)]
        y=self.make(s,history=history,offline=archive,seal=key)
        self.assertEqual(y["slots"][0]["m"],0)
        archive["packets"][0]["slots"][0]["success"]=True
        self.assertRaises(ValueError,self.make,s,offline=archive,seal=key)
        self.assertRaises(ValueError,self.make,s,history=history,offline=archive,seal=digest(archive))
        first["success"]=True
        self.assertRaises(ValueError,batch.freeze,s,packets,lambda *_:True)
        self.assertRaises(ValueError,batch.freeze,s,packets[:-1],lambda *_:True)

    def test_unselected_forgery_and_unsafe(self):
        s=scope("E")
        p=packet(s)
        for change in ("stale","foreign","shift","repeat","mask"):
            q=deepcopy(p)
            if change=="stale": q["sampler"]=digest("foreign")
            if change=="foreign": q["slots"][0]["slot"]="pilot.17.C.1.0"
            if change=="shift": q["slots"][0]["target"]["visible"]["spec"]="changed"
            if change=="repeat": q["slots"][0]["receipt_sha256"]=q["slots"][1]["receipt_sha256"]
            if change=="mask": q["slots"][0]["target"]["result"]["verdict"]["verified"]=False
            self.assertRaises(ValueError,self.make,s,packet=q,verify=lambda *_:True)
        self.assertRaises(ValueError,self.make,s,packet=p,verify=lambda *_:False)
        self.assertRaises(ValueError,self.make,scope("A"),packet=p)
        for unsafe,passed in ((True,True),(True,False),(False,False)):
            q=deepcopy(p)
            for b in q["slots"]:
                b["unsafe"]=unsafe
                r=b["target"]["result"]
                r.update(unsafe=unsafe,passed=passed)
                r["verdict"].update(unsafe=unsafe,passed=passed)
            x=self.make(s,packet=q,verify=lambda *_:True)
            self.assertEqual((x["k"],x["sft"]),(0,1024))
        p["slots"][0].update(sent=False,target=None)
        p["slots"][1].update(target=None)
        x=self.make(s,packet=p,verify=lambda *_:True)
        self.assertEqual([s["status"] for s in x["slots"]],["skipped","failed_request"])

    def test_position_order_and_dose_exhaustion(self):
        rows=[label(self.t,target("i"),2048),label(self.t,target("j","EDIT"),2048)]
        for mode,n,spent in (("main",1,0),("dose",1,0),("dose",24,175),("dose",32,192)):
            x=batch.assemble("D",mode,n,spent,self.plan,self.bank,rows)
            a=layout("D",mode,n,spent,[r["positions"] for r in rows])
            self.assertEqual([s["use"] for s in x["slots"]],a["targets"])
            self.assertEqual([(r["source"],p) for r in x["micro"] if r["tag"]=="S" for p in r["use"]],
                             [self.plan[j] for j in a["sft_offsets"]])
        self.assertEqual(x["sft"],1024)
        self.assertTrue(all(s["m"]>0 and s["k"]==0 for s in x["slots"]))

    def test_mask_crossing_boundary_and_causal_shift(self):
        a=dict(action="HOLD",evidence_ref="abc")
        raw=canonical(a)
        parts=[raw[:raw.index("H")+1].encode(),b"OL",raw[raw.index("D"):].encode()]
        tok=NS(model=NS(decode_single_token_bytes=lambda i:parts[i]))
        self.assertEqual(active(tok,raw,[0,1,2]),[1])
        r=deepcopy(self.bank["0"])
        r["use"]=r["positions"][::5]
        m=Student()
        actual=step.causal_sum(m,r)
        ids=torch.tensor([r["ids"]])
        logits=m.lm_head(m.model(ids,False).last_hidden_state[0])
        pos=torch.tensor(r["use"])
        expected=F.cross_entropy(logits[pos-1],ids[0,pos],reduction="sum")
        self.assertTrue(torch.allclose(actual,expected))
        got=torch.autograd.grad(actual,tuple(step.params(m).values()))
        want=torch.autograd.grad(expected,tuple(step.params(m).values()))
        self.assertTrue(all(torch.allclose(a,b) for a,b in zip(got,want)))
        self.assertNotIn(len(r["ids"])-1,r["positions"])
        r["positions"].append(len(r["ids"])-1)
        r["mask_sha256"]=digest([r["ids"],r["positions"]])
        self.assertRaises(ValueError,check,r)

    def test_malformed_or_duplicate_positions(self):
        self.assertRaises(ValueError,batch.assemble,"A","main",1,0,self.plan[:1]+self.plan[:-1],self.bank,[])
        x=self.prepared("C")
        m=Student()
        opt=step.optimizer(m)
        fp=step.fingerprint(step.params(m))
        h=digest(x)
        x["micro"][-1]["use"][0]+=1
        for key in (h,digest(x)):
            self.assertRaises(ValueError,step.update,m,opt,x,key,fp)
        self.assertFalse(opt.state)
        self.assertEqual(fp,step.fingerprint(step.params(m)))

    def test_overflow_and_verified_info(self):
        record=target(100,"CHECK")
        self.assertEqual(label(self.t,record,2048)["status"],"ok")
        record["result"]["verdict"]["new_info_verified"]=False
        self.assertRaises(ValueError,label,self.t,record,2048)
        self.assertEqual(encode(self.t,record["visible"],dict(action="EDIT",evidence_ref="x"*8,
                         path="dut.sv",diff="x"*510))["status"],"overflow")

    def test_failure_rolls_back(self):
        x=self.prepared("E")
        m=Student()
        opt=step.optimizer(m)
        fp=step.fingerprint(step.params(m))
        original=opt.step
        def fail():
            original()
            raise RuntimeError("synthetic")
        with patch.object(opt,"step",side_effect=fail):
            self.assertRaises(RuntimeError,step.update,m,opt,x,digest(x),fp)
        self.assertEqual(fp,step.fingerprint(step.params(m)))
        self.assertFalse(opt.state)
