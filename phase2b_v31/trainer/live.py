"""Single-device Phase 2B.0 worker. Only M supplies IPC and controls the lease.

No CLI, subprocess, account, scheduler, network or teacher client code. Development
states and raw actions stay on the private filesystem. Only technical counts and
hashes go through the progress callback.
"""
from collections import Counter, defaultdict
from dataclasses import asdict
from functools import wraps
import gc
import math
from pathlib import Path
import re
import resource
import time

import torch
import torch.nn.functional as F

from . import development, run
from .online import D_ARMS, features, sample_seed, selection, stream
from .slots import ONLINE, TOOLS, inspect_attempt, parse, read
from .store import (load_json, once, read_tensor, restore_state, rng_restore, rng_state,
                    save_json, save_tensor)
from .student import (STUDENT, checksum, decode, digest, fingerprint, install,
                      load_student, prefix, require, tokenizer, trainable)
from .update import (cosine, effective_difference, gradients, norm, optimizer, policy,
                     snapshot as take_snapshot)

REVISION = "849378c8db0d4537b7c6731738147378729d8920"
LOW = {"Q4", "Q8"}
SHORT = {"W2+", "W3", "W4-K", "W4-R", "O-soft", "O-hard", "P+", "P0"}


def _stage(fn):
    @wraps(fn)
    def call(self,*args,**kw):
        name = fn.__name__
        if name in {"short","withdraw"}:
            arm = args[0] if args else kw["arm"]
            require(arm in SHORT | {"S0"}, "arm")
            name += "-" + arm
        require(self._stage is None and not self.closed,"worker state")
        self._stage, self._started = name, time.monotonic()
        self._attempt = time.time_ns()
        try:
            self._notify(dict(state="running"))
            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()
            result = fn(self,*args,**kw)
            if torch.cuda.is_available():
                torch.cuda.synchronize()
            result = dict(result,seconds=time.monotonic()-self._started,
                          host_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          gpu_peak_bytes=torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None,
                          gpu_reserved_bytes=torch.cuda.max_memory_reserved() if torch.cuda.is_available() else None)
            self._notify(dict(state="done",result=result))
            return result
        except BaseException as exc:
            # Do not persist exception messages which might contain private inputs.
            self._notify(dict(state="failed",error=type(exc).__name__,
                              oom=isinstance(exc,torch.OutOfMemoryError)),dispatch=False)
            raise
        finally:
            self._stage = None
    return call


def _proof(directory,head,step):
    """Check the actual LoRA matrices, gradients and optimizer against the committed update."""
    event = head["events"][step-1]
    proof = read_tensor(directory/"audit"/f"{step}.pt",event["audit_sha256"])
    old,new = proof["pre"],proof["post"]
    require(old["bind"]==new["bind"]==head["bind"] and old["step"]==step-1 and
            new["step"]==step and digest(proof["micro"])==event["micro_sha256"],"audit binding")
    a,b = old["weights"],new["weights"]
    metrics=event["metrics"]
    require(metrics==proof["metrics"] and metrics["before"]==old["fingerprint"]==fingerprint(a)
            and metrics["after"]==new["fingerprint"]==fingerprint(b) and
            a.keys()==b.keys() and metrics["before"]!=metrics["after"],"adapter identity")
    require(sum(metrics["counts"].values())==1024 and metrics["iteration"]==step and
            metrics["nonfinite"] is False and metrics["backward_tokens"]>0 and
            0<metrics["postclip"]<=1.00001 and math.isfinite(metrics["preclip"])
            and metrics["preclip"]>0,"nonfinite or empty update")
    raw,clipped=proof["grads"]["preclip"],proof["grads"]["postclip"]
    require(raw.keys()==clipped.keys()==b.keys() and len(b)>0,"gradient coverage")
    require(all(x.dtype==torch.float32 and torch.isfinite(x).all() for group in
                (a,b,raw,clipped) for x in group.values()),"gradient precision or finiteness")
    require(math.isclose(norm(raw),metrics["preclip"],rel_tol=1e-4) and
            math.isclose(norm(clipped),metrics["postclip"],rel_tol=1e-4),"gradient norms")
    moments=new["optimizer"]["state"]
    require(len(moments)==len(b) and all(int(s["step"])==step and all(
        s[k].dtype==torch.float32 and torch.isfinite(s[k]).all()
        for k in ("exp_avg","exp_avg_sq")) for s in moments.values()),"optimizer verification")
    stats={name:dict(gradient=raw[name].norm().item(),before=a[name].norm().item(),
                     after=b[name].norm().item(),delta=(b[name]-a[name]).norm().item())
           for name in b}
    effective=effective_difference(a,b)
    require(math.isfinite(effective["total"]) and effective["total"]>0,"no effective LoRA update")
    return dict(step=step,gradients=stats,preclip=metrics["preclip"],postclip=metrics["postclip"],
                effective=effective,pre=old["fingerprint"],post=new["fingerprint"],
                audit_sha256=event["audit_sha256"],moments=len(moments))


def _numeric_rows(rows):
    """Use each of eight parent designs once. Two hold and two rebuild, then four edit."""
    groups=defaultdict(dict)
    for row in rows:
        require(row["partition"]=="numeric","precision split")
        key=(row["project"],row["parent"])
        require(row["kind"] not in groups[key],"duplicate numeric sibling")
        groups[key][row["kind"]]=row
    require(len(groups)==8 and all(len(x)==2 and "edit" in x for x in groups.values()),"numeric pairs")
    controls,edits=[],[]
    seen=Counter()
    for k,g in sorted(groups.items()):
        kind="hold" if "hold" in g else "rebuild"
        # Alternate assignments inside each project/category in frozen parent order.
        ctr=(k[0],kind)
        if seen[ctr]%2:
            edits.append(g["edit"])
        else:
            controls.append(g[kind])
        seen[ctr]+=1
    require(len(edits)==len(controls)==4 and Counter(r["kind"] for r in controls)==
            {"hold":2,"rebuild":2},"precision strata")
    return controls+edits


def _measure(m, prefix_ids, continuation):
    """A local CE/gradient diagnostic at fixed low-precision input IDs. No optimizer."""
    require(prefix_ids and continuation and len(continuation)<=8,"probe tokens")
    dev=next(iter(trainable(m).values())).device
    prior=rng_state()
    old_mode=m.training
    m.train()  # enables non-reentrant activation checkpointing; Qwen4 dropout is zero
    m.zero_grad(set_to_none=True)
    try:
        ids=torch.tensor([prefix_ids+continuation],device=dev)
        x=m.model(input_ids=ids,use_cache=False).last_hidden_state[0]
        at=torch.arange(len(prefix_ids),ids.shape[1],device=dev)
        logits=m.lm_head(x.index_select(0,at-1)).float()
        ce=F.cross_entropy(logits,ids[0,at])
        require(torch.isfinite(ce).item(),"probe loss")
        ce.backward()
        require(all(p.grad is not None for p in trainable(m).values()),"probe gradient")
        grad={n:g.cpu() for n,g in gradients(m).items()}
        magnitude=norm(grad)
        require(math.isfinite(magnitude) and magnitude>0,"probe gradient norm")
        return dict(input_sha256=digest([prefix_ids,continuation]),ce=ce.item(),
                    gradient=grad,grad_norm=magnitude,top=logits.detach().argmax(-1).tolist(),
                    logits_sha256=fingerprint({"z":logits}))
    finally:
        m.zero_grad(set_to_none=True)
        m.train(old_mode)
        rng_restore(prior)


def _compare(a,b):
    require(a["input_sha256"]==b["input_sha256"] and len(a["top"])==len(b["top"]),
            "unpaired token probe")
    return dict(ce_low=a["ce"],ce_b16=b["ce"],gradient_cosine=cosine(a["gradient"],b["gradient"]),
                top1_matches=sum(i==j for i,j in zip(a["top"],b["top"])),positions=len(a["top"]))


class Live:
    """One binding per worker. Reuse one base between warmup, generation and short arms."""
    def __init__(self,batch,lock_sha256,*,verify,select,ask=None,score=None,privileged=None,
                 snapshot="../cache/student",precision="Q4",context=2048,cap=512,
                 manifest=None,schedule=None,progress=None,local_only=False):
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,80}",batch) and
                re.fullmatch(r"[0-9a-f]{64}",lock_sha256),"batch or lock")
        require(precision in LOW|{"B16"} and context in {2048,4096} and
                type(cap) is int and 0<cap<=1024,"decode configuration")
        require(callable(verify) and callable(select),"IPC callbacks")
        require(manifest is not None, "explicit verified manifest required")
        require(manifest["student"]==STUDENT and manifest["revision"]==REVISION
                and manifest["precision"]==precision and manifest["context"]==context and
                len(manifest["shards"])==33 and
                all(re.fullmatch("[0-9a-f]{64}",v) for v in manifest["shards"].values()),"manifest")
        self.batch,self.lock,self.manifest=batch,lock_sha256,manifest
        self.base=run.identity(manifest)
        self.precision,self.context,self.cap=precision,context,cap
        self.snapshot,self.schedule,self.progress=snapshot,schedule,progress
        self.local_only=local_only
        self.hooks=dict(verify=verify,select=select,ask=ask,score=score,privileged=privileged)
        self.root=Path("train")/batch/"live"/precision
        self.ckpt=Path("checkpoints")/batch
        self.m=self.t=self.clean=None
        self.closed=False
        self._stage=None

    def _notify(self,detail,dispatch=True):
        msg=dict(batch=self.batch,precision=self.precision,operation=self._stage,
                 attempt_ns=self._attempt,updated_ns=time.time_ns(),state="running")
        msg.update(detail)
        save_json(self.root/"status.json",msg)
        if msg["state"]!="running":
            save_json(self.root/"attempts"/f"{self._attempt}-{msg['state']}.json",msg,exclusive=True)
        if dispatch and self.progress:
            self.progress(dict(msg))

    def _ready(self):
        require(self.m is not None and not self.closed and self.m.base_sha256==self.base,"base not loaded")

    @_stage
    def load(self):
        require(self.m is None and torch.cuda.is_available() and torch.cuda.device_count()==1,
                "one GPU worker")
        require(str(torch.__version__).split("+")[0]=="2.10.0" and torch.version.cuda=="12.8",
                "GPU runtime lock")
        once(self.root/"binding.json",dict(batch=self.batch,lock=self.lock,base=self.base,
             precision=self.precision,context=self.context,cap=self.cap,local_only=self.local_only))
        self.t=tokenizer(self.snapshot)
        self.m,info=load_student(self.snapshot,self.manifest,seed=17,progress=self._notify)
        self._ready()
        self.clean=take_snapshot(self.m)
        require(len(self.clean)==80 and all(not x.count_nonzero() for k,x in self.clean.items()
                if k.endswith(".lora_B")),"initial LoRA")
        matrices=info["matrices"]
        experts=[x for x in matrices.values() if len(x["shape"])==3]
        require(len(experts)==80 and len(matrices)==684 and
                all(r["precision"]==self.precision for r in matrices.values()),"matrix coverage")
        save_json(self.root/"loads"/f"{self._attempt}.json",info,exclusive=True)
        return dict(base=self.base,initial=fingerprint(self.clean),expert_matrices=len(experts),
                    matrix_bytes=sum(x["bytes"] for x in matrices.values()),matrices=len(matrices),
                    expert_bytes=sum(x["bytes"] for x in experts),adapter_numel=sum(x.numel() for x in self.clean.values()))

    def _committed(self,arm):
        self._ready()
        require(arm in SHORT|{"S0"},"checkpoint arm")
        phase="probe_warmup" if arm=="S0" else "probe"
        folder=self.ckpt/phase/"17"/arm
        start=load_json(folder/"start.json")
        recipe=run.Recipe(**start["recipe"])
        recipe.validate()
        require(recipe.arm==arm and recipe.phase==phase and recipe.batch==self.batch
                and recipe.context==self.context and recipe.cap==self.cap
                and recipe.local_only==self.local_only, "checkpoint scope")
        if arm=="S0":
            require(recipe.precision in LOW and recipe.lock_sha256==self.lock,"temporary origin")
        base=run.identity(dict(self.manifest,precision=recipe.precision))
        require(recipe.base_sha256==base and
                (recipe.precision==self.precision or self.precision=="B16" and arm=="S0"),"base drift")
        head=load_json(folder/"commit.json")
        require(head["bind"]==digest(asdict(recipe)) and head["step"]==recipe.steps==len(head["events"]),
                "incomplete checkpoint")
        dest=folder/"verified"/f"{head['step']}.pt"
        payload=read_tensor(dest,head["sha256"])
        require(payload["bind"]==head["bind"] and payload["step"]==head["step"]
                and fingerprint(payload["weights"])==payload["fingerprint"]==head["fingerprint"] and
                head["events"][-1]["policy_after"]==digest([base,head["fingerprint"]]),"durable state")
        return recipe,head,payload

    def _origin(self):
        recipe,head,state=self._committed("S0")
        report=load_json(self.root.parent/recipe.precision/"warmup.json")
        require(report["policy_after"]==head["events"][0]["policy_after"] and
                report["adapter"]==head["fingerprint"],"warmup checks missing")
        install(self.m,state["weights"])
        return recipe.precision,state["weights"]

    @_stage
    def warmup(self):
        self._ready()
        require(self.precision in LOW,"no B16 warmup")
        recipe=run.Recipe(self.batch,"S0",17,"probe_warmup",1,self.lock,self.base,
                          fingerprint(self.clean),self.precision,context=self.context,cap=self.cap,
                          local_only=self.local_only)
        head=run.start(self.m,self.t,recipe,self.manifest,self.clean,self.hooks)
        entry=head["events"][0]
        folder=self.ckpt/"probe_warmup"/"17"/"S0"
        proof=_proof(folder,head,1)
        require(proof["pre"]==recipe.origin_sha256 and proof["post"]==head["fingerprint"]
                and entry["sft"]==1024 and not entry["blocks"] and
                all(x["before"]==0 for k,x in proof["gradients"].items() if k.endswith(".lora_B"))
                and any(x["gradient"]>0 and x["delta"]>0 for k,x in proof["gradients"].items()
                        if k.endswith(".lora_B")),"initial gradient evidence")
        _,check,payload=self._committed("S0")
        require(check==head and fingerprint(trainable(self.m))==head["fingerprint"],"update evidence")
        install(self.m,self.clean)
        restore_state(self.m,optimizer(self.m),payload,head["bind"])
        require(policy(self.m,self.base)==entry["policy_after"],"reload")
        export=run.export_adapter(Path("."),recipe,1)
        save_json(self.root/"warmup_gradients.json",proof)
        summary=dict(policy_before=entry["policy_before"],policy_after=entry["policy_after"],
                     adapter=head["fingerprint"],step=1,sft=1024,preclip=proof["preclip"],
                     postclip=proof["postclip"],effective=proof["effective"]["total"],
                     moments=proof["moments"],adapter_file_sha256=export,
                     checkpoint_sha256=head["sha256"],reloaded=True)
        once(self.root/"warmup.json",summary)
        return summary

    def _sample(self,idx,row,out,seed,*,greedy=False,cap=None):
        p=prefix(self.t,row["visible"])
        cap=cap or self.cap
        binding=digest([row["id"],p,seed,greedy,cap])
        if not out.exists():
            self._notify(dict(stage="decoding",index=idx))
            tic=time.monotonic()
            sample=decode(self.m,self.t,p,seed,cap,self.context,sample=not greedy)
            once(out,dict(binding=binding,sample=sample,seconds=time.monotonic()-tic))
        record=load_json(out)
        sample=record["sample"]
        require(record["binding"]==binding and sample["prefix_sha256"]==digest(p) and
                sample["seed"]==seed and 0<sample["tokens"]<=cap,"sample replay")
        return p,sample

    @_stage
    def numeric(self):
        low,origin=self._origin()
        root=self.root/"numeric"
        reference=self.root.parent/low/"numeric"
        rows=_numeric_rows(read("data/numeric.jsonl"))
        key=dict(seed=17,step=1,arm="W4-K")
        pairing=dict(adapter=fingerprint(origin),ids=[digest(v["visible"]) for v in rows],
                     context=self.context,cap=self.cap,low=low)
        if self.precision=="B16":
            require(load_json(reference/"pairing.json")==pairing and
                    (reference/"result.json").exists(),"need Q4 probe first")
        once(root/"pairing.json",pairing)
        samples=[]
        visits=[]
        for i,row in enumerate(rows):
            p,s=self._sample(i,row,root/f"sample-{i}.json",sample_seed(key,i))
            act,u=inspect_attempt(self.t,s)
            visits.append(features(i,row["visible"],s,act,u))
            samples.append((p,s))
        selected=selection(key,visits,[])["critical"]
        once(root/"visits.json",dict(visits=visits,selected=selected))
        report=dict(sites=8,policy_before=policy(self.m,self.base),
                    tokens=sum(s["tokens"] for p,s in samples),adapter=pairing["adapter"])
        if self.precision=="B16":
            before=load_json(reference/"visits.json")
            report.update(action_flips=sum(i["student_action_sha256"]!=j["student_action_sha256"]
                          for i,j in zip(before["visits"],visits,strict=True)),
                          selected_overlap=len(set(selected)&set(before["selected"])))
        # Freeze the low-precision sample as a diagnostic target, never an optimization step.
        # Both precisions use the same first eight generated token IDs, including EOS if present.
        summaries=[]
        for i,(p,s) in enumerate(samples):
            self._notify(dict(stage="numeric_gradient",index=i))
            path=root/f"measure-{i}.json"
            q=load_json(reference/f"sample-{i}.json")["sample"]
            require(q["prefix_sha256"]==digest(p) and q["seed"]==s["seed"],"numeric alignment")
            fixed=(q["output_ids"]+([q["stop_id"]] if q.get("stop_id") is not None else []))[:8]
            require(fixed,"empty numeric target")
            if not path.exists():
                measurement=_measure(self.m,p,fixed)
                sha=save_tensor(root/f"measure-{i}.pt",measurement)
                one={k:measurement[k] for k in ("ce","grad_norm","input_sha256","logits_sha256")}
                if self.precision=="B16":
                    old=load_json(reference/f"measure-{i}.json")
                    other=read_tensor(reference/f"measure-{i}.pt",old["sha256"])
                    one.update(_compare(other,measurement))
                once(path,dict(one,sha256=sha))
            data=load_json(path)
            require(data["input_sha256"]==digest([p,fixed]) and
                    checksum(root/f"measure-{i}.pt")==data["sha256"],"numeric evidence")
            summaries.append(data)
        report["local_ce_mean"]=sum(r["ce"] for r in summaries)/8
        if self.precision=="B16":
            report.update(top1=sum(r["top1_matches"] for r in summaries)/sum(r["positions"] for r in summaries),
                          gradient_cosine_mean=sum(r["gradient_cosine"] for r in summaries)/8)
        require(fingerprint(trainable(self.m))==pairing["adapter"],"numeric policy mutation")
        once(root/"result.json",report)
        return report

    @_stage
    def calibrate(self):
        require(not self.local_only and self.precision in LOW,"no D calibration")
        _,origin=self._origin()
        require(self.schedule is not None, "explicit schedule required")
        order,commitment=self.schedule
        dev=list(read("data/dev.jsonl"))
        require(len(dev)==96 and set(order)=={x["id"] for x in dev},"calibration coverage")
        root=self.root/"calibration"
        frozen=policy(self.m,self.base)
        once(root/"policy.json",dict(policy_before=frozen,adapter=fingerprint(origin),
             batch=self.batch,lock_sha256=self.lock,base_sha256=self.base))
        position={k:i for i,k in enumerate(order)}
        def verify(row,attempt):
            i=position[row["id"]]
            self._notify(dict(stage="verifying",index=i,total=96))
            tic=time.monotonic()
            verdict=self.hooks["verify"](row,attempt)
            require(type(verdict["passed"]) is bool,"verification schema")
            save_json(root/f"verify_time-{i}.json",dict(seconds=time.monotonic()-tic))
            return verdict
        def sample(m,t,p,seed,cap,limit):
            i=streams[seed]
            self._notify(dict(stage="decoding",index=i,total=96))
            tic=time.monotonic()
            result=decode(m,t,p,seed,cap,limit)
            result["decode_s"]=time.monotonic()-tic
            return result
        streams={stream("calibration",17,i):i for i in range(96)}
        records=development.calibration(self.m,self.t,{x["id"]:x for x in dev},order,commitment,
                  root,self.base,verify,self.context,self.cap,sampler=sample)
        seal=load_json(root/"complete.json")
        require(digest(records)==seal["sha256"] and len(records)==96 and policy(self.m,self.base)==frozen,
                "calibration seal")
        once(root/"records.json",records)
        stats=[load_json(root/f"sample-{i}.json")["sample"] for i in range(96)]
        return dict(sites=len(records),policy_before=frozen,records_sha256=seal["sha256"],
                    records_file_sha256=checksum(root/"records.json"),requests=0,
                    tokens=sum(x["tokens"] for x in stats),decode_s=sum(x["decode_s"] for x in stats))

    def bootstrap(self):
        result={}
        if self.m is None:
            result["load"]=self.load()
        result["warmup"]=self.warmup()
        result["numeric"]=self.numeric()
        if not self.local_only:
            result["calibrate"]=self.calibrate()
        return result

    @_stage
    def short(self,arm,*,teacher=None,lock_sha256=None,steps=4,stop_at=None):
        require(arm in SHORT and self.precision in LOW,"short arm")
        if arm in D_ARMS:
            require(not self.local_only and callable(self.hooks["ask"]),"D hook")
        if arm=="P+":
            require(callable(self.hooks["privileged"]),"P+ hook")
        if arm in {"O-hard","O-soft"}:
            require(callable(self.hooks["score"]),"O hook")
        _,origin=self._origin()
        recipe=run.Recipe(self.batch,arm,17,"probe",steps,lock_sha256 or self.lock,self.base,
                          fingerprint(origin),self.precision,teacher,self.context,self.cap,
                          local_only=self.local_only)
        recipe.validate()
        if arm in D_ARMS:
            once(self.root/"probe_teacher.json",dict(teacher=teacher,lock=recipe.lock_sha256))
        folder=self.ckpt/"probe"/"17"/arm
        head=run.start(self.m,self.t,recipe,self.manifest,origin,self.hooks,stop_at)
        entries=head["events"]
        require(entries[0]["policy_before"]==digest([self.base,recipe.origin_sha256])
                and entries[-1]["policy_after"]==policy(self.m,self.base),"short policy mismatch")
        for event in entries:
            require(event["metrics"]["preclip"]>0 and not event["metrics"]["nonfinite"],
                    "short gradient check")
            if "audit_sha256" in event:
                out=self.root/"short"/arm/f"gradient-{event['step']}.json"
                if not out.exists():
                    once(out,_proof(folder,head,event["step"]))
        if head["step"]==steps:
            self._committed(arm)
            run.export_adapter(Path("."),recipe,steps)
        return dict(arm=arm,steps=head["step"],complete=head["step"]==steps,
                    origin=entries[0]["policy_before"],policy_after=entries[-1]["policy_after"],
                    journal_sha256=checksum(folder/"commit.json"),
                    sent=sum(b.get("send_seq") is not None for e in entries for b in e["blocks"]),
                    effective_steps=sum(e["effective"] for e in entries),
                    transitions=sum(e["transitions"] for e in entries))

    @_stage
    def withdraw(self,arm):
        require(self.precision in LOW,"withdrawal precision")
        recipe,head,payload=self._committed(arm)
        install(self.m,self.clean)
        restore_state(self.m,optimizer(self.m),payload,head["bind"])
        frozen=policy(self.m,self.base)
        require(frozen==head["events"][-1]["policy_after"],"withdrawal adapter")
        root=self.root/"withdraw"/arm
        rows=list(read("data/reload.jsonl"))
        require(len(rows)==len({r["id"] for r in rows})==8 and
                all(r["partition"]=="reload" for r in rows),"reload set")
        once(root/"binding.json",dict(policy=frozen,arm=arm,inputs=digest(rows),checkpoint=head["sha256"]))
        counts=[]
        for i,row in enumerate(rows):
            out=root/f"episode-{i}.json"
            if not out.exists():
                once(out,self._episode(root,i,row))
            counts.append(load_json(out))
        require(policy(self.m,self.base)==frozen,"withdrawal mutation")
        return dict(policy_after=frozen,clean_reload=True,teacher_free_reload_count=len(counts),
                    teacher_forwards=0,teacher_requests=0,
                    calls=sum(x["calls"] for x in counts),tokens=sum(x["tokens"] for x in counts),
                    tool_errors=sum(x["tool_errors"] for x in counts))

    def _episode(self,root,i,row):
        tic=time.monotonic()
        calls=tokens=tools=edits=errors=0
        trajectory=[]
        while calls<8 and tokens<1536 and tools<4 and edits<2 and time.monotonic()-tic<600:
            seed=stream("withdraw",17,i,calls)
            _,sample=self._sample(i,row,root/f"case-{i}-{calls}.json",seed,
                                  greedy=True,cap=min(self.cap,1536-tokens))
            calls+=1
            tokens+=sample["tokens"]
            if time.monotonic()-tic>=600:
                break
            try:
                action=parse(sample["text"])["action"]
            except (ValueError,TypeError,RecursionError):
                action=None
            result=self.hooks["verify"](row,sample["text"])
            errors+=int(result.get("tool_error",False))
            edits+=int(action=="EDIT")
            tools+=int(action in TOOLS)
            trajectory.append(dict(before=digest(row["visible"]),after=digest(result["visible"]),
                valid=result["valid"],passed=result["passed"],receipt=result["receipt"],reason=result["reason"]))
            if action in {None,"SUBMIT","HOLD"} or result["visible"]==row["visible"]:
                break
            row=dict(row,visible=result["visible"])
        return dict(calls=calls,tokens=tokens,tools=tools,edits=edits,tool_errors=errors,
                    elapsed=time.monotonic()-tic,trajectory=trajectory)

    def close(self):
        self.m=self.t=self.clean=None
        self.closed=True
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
