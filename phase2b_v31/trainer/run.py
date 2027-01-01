"""M's in-process trainer API. No command line GPU or network launcher."""
from dataclasses import asdict, dataclass
from pathlib import Path
import random
import re
import time

import torch

from .online import D_ARMS, Visits, collect, selection
from .slots import Course, ONLINE, assemble
from .store import (Store, adapter, atomic, load_json, once, read_tensor,
                    rng_state, save_json)
from .student import (canonical, checksum, decode, digest, fingerprint, install,
                      require, trainable)
from .update import optimizer, policy, train_step


@dataclass(frozen=True)
class Recipe:
    batch: str
    arm: str
    seed: int
    phase: str
    steps: int
    lock_sha256: str
    base_sha256: str
    origin_sha256: str
    precision: str
    teacher: str | None = None
    context: int = 2048
    cap: int = 512
    tau: float | None = None
    local_only: bool = False

    def validate(self):
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,80}",self.batch), "batch")
        require(all(re.fullmatch("[a-f0-9]{64}",x) for x in (
                self.lock_sha256,self.base_sha256,self.origin_sha256)), "lock, base and origin required")
        require(self.arm in ONLINE | {"S0","W2+"} and self.phase in
                {"probe_warmup","probe","warmup","train"}, "recipe")
        require(self.seed in {17,29,43} and self.context in {2048,4096} and
                1<=self.cap<=1024 and self.precision in {"Q4","Q8","B16"}, "training settings")
        require((self.arm=="S0") == self.phase.endswith("warmup"), "warmup identity")
        require((self.precision=="B16") == (self.arm=="B16-K"), "precision arm")
        if self.arm in D_ARMS:
            require(not self.local_only and self.teacher in {"deepseek-flash","deepseek-v4-pro"}, "D route")
        else:
            require(self.teacher is None, "unexpected D route")
        if self.phase!="train" or self.arm not in {"W2+","W3","W4-R","W4-K"} or self.local_only:
            require(self.seed==17, "seed")
        if self.phase.endswith("warmup"):
            require(self.steps == (1 if self.phase=="probe_warmup" else 32), "warmup length")
        elif self.phase=="probe":
            require(self.steps == 4 if self.arm in D_ARMS | {"W2+"} else 1<=self.steps<=4, "probe steps")
        elif self.local_only or self.arm=="B16-K":
            require(self.steps==8,"local pilot or precision")
        elif self.arm in {"O-soft","O-hard","P+","P0"}:
            require(self.steps in {8,32}, "paired length")
        else:
            require(self.steps in {32,64,128} and self.tau and self.tau>0, "matrix length and time cap")

    def key(self,step,before):
        return dict(batch=self.batch,arm=self.arm,seed=self.seed,step=step,policy_before=before,
                    lock_sha256=self.lock_sha256,teacher=self.teacher)


def identity(manifest):
    return digest({k:manifest[k] for k in ("student","revision","shards","precision","context")})


def path_for(recipe):
    return Path(recipe.batch)/recipe.phase/str(recipe.seed)/recipe.arm


def start(m,t,recipe,manifest,origin,hooks,stop_at=None):
    """Start or restore a single locked arm. Caller loads the verified base and supplies origin A/B."""
    recipe.validate()
    require(identity(manifest)==recipe.base_sha256==m.base_sha256 and manifest["precision"]==recipe.precision
            and recipe.context==manifest["context"],"base identity")
    require(len(trainable(m))==80 and all(p.is_cuda for p in trainable(m).values()),"production device")
    started = time.time_ns()
    course = Course(t,recipe.phase,recipe.context,recipe.seed)
    return execute(m,t,recipe,origin,hooks,course,Path("."),stop_at,started)


def execute(m,t,recipe,origin,hooks,course,root,stop_at=None,started=None,sampler=decode):
    recipe.validate()
    bind = digest(asdict(recipe))
    require(recipe.origin_sha256 == fingerprint(origin), "forked origin")
    if recipe.arm=="S0":
        require(all(not p.count_nonzero() for k,p in origin.items() if k.endswith(".lora_B")), "nonzero warmup")
    arm_path = path_for(recipe)
    ckpt = root/"checkpoints"/arm_path
    logs = root/"train"/arm_path
    count = recipe.steps if stop_at is None else stop_at
    require(0<count<=recipe.steps,"endpoint")
    initial = ckpt/"start.json"
    store = Store(ckpt,bind,started or time.time_ns())
    with store.locked():
        if initial.exists():
            store.started_ns = load_json(initial)["started_ns"]
        code = {p.name:checksum(p) for p in Path(__file__).parent.glob("*.py") if not p.name.startswith("test_")}
        once(initial,dict(recipe=asdict(recipe),started_ns=store.started_ns,code=code))
        opt = optimizer(m)
        if store.ptr.exists():
            prev = store.load(m,opt)
        else:
            install(m,origin)
            random.seed(recipe.seed)
            torch.manual_seed(recipe.seed)
            prev = store.commit(m,opt,None)
        engine = Visits(m,t,hooks["verify"],recipe.context,recipe.cap,sampler)
        require(prev["step"] <= count, "cannot rewind a committed arm")
        for step in range(prev["step"]+1,count+1):
            directory = logs / str(step)
            try:
                prev = advance(recipe,store,prev,engine,opt,hooks,course,directory)
            except BaseException as exc:
                # Exception payloads can contain input strings. Keep type and stage privately.
                save_json(directory/f"failure-{time.time_ns()}.json",dict(
                    step=step,policy_before=prev["fingerprint"],kind=type(exc).__name__,
                    nonfinite="nonfinite" in str(exc),oom=isinstance(exc,torch.OutOfMemoryError)),
                    exclusive=True)
                raise
        if count==recipe.steps and recipe.arm in ONLINE:
            prev["has_tool_transition"] = any(event["transitions"] for event in prev["events"])
        return prev


def advance(recipe,store,prev,engine,opt,hooks,course,directory):
    m = engine.m
    step = prev["step"] + 1
    require(fingerprint(trainable(m))==prev["fingerprint"], "not latest adapter")
    before = policy(m,recipe.base_sha256)
    key = recipe.key(step,before)
    plan, rows = course.step(step,recipe.arm in ONLINE)
    if recipe.arm in ONLINE:
        require(len(rows)==len({r["id"] for r in rows})==8 and
                all((r["kind"]=="edit")== (i>=4) for i,r in enumerate(rows)), "curriculum")
    else:
        require(not rows,"SFT visited online sites")
    once(directory/"plan.json",dict(key=key,plan=plan,starts=[digest(x["visible"]) for x in rows]))
    tic = time.monotonic()
    sites = [engine.visit(key,i,row,directory) for i,row in enumerate(rows)]
    require(policy(m,recipe.base_sha256)==before,"visit policy")
    event = selection(key,[s["info"] for s in sites],plan)
    once(directory/"selection.json",event)
    barrier = directory/"selection_seq.json"
    if not barrier.exists():
        seq = hooks["select"](load_json(directory/"selection.json"))
        require(type(seq) is int and seq>=0, "durable sequence")
        once(barrier,dict(selection_seq=seq,event_sha256=digest(event),ns=time.time_ns()))
    saved = load_json(barrier)
    require(saved["event_sha256"]==digest(event),"selection changed")
    seq = saved["selection_seq"]
    elapsed = time.monotonic()-tic
    receipt = directory/"supervision.json"
    if receipt.exists():
        locked = load_json(receipt)
        require(locked["event_sha256"]==digest(event) and locked["seq"]==seq, "stale supervision")
        labels = {int(i):v for i,v in locked["labels"].items()}
        blocks, swap = locked["blocks"],locked["swap"]
    else:
        labels, blocks, swap = collect(engine,opt,sites,event,seq,directory,hooks)
        once(receipt,dict(event_sha256=digest(event),seq=seq,labels={str(k):v for k,v in labels.items()},
                          blocks=blocks,swap=swap))
    micro, doses = assemble(course.bank, plan, recipe.arm, event["selected"],labels)
    require(policy(m,recipe.base_sha256)==before,"supervision policy")
    for b in blocks:
        dose = doses[b["id"]]
        if recipe.arm in {"O-soft","O-hard"}:
            b["slot_weight"] = dose
        else:
            b["targets"] = dose
    once(directory/"micro.json",micro)
    third = (step-1)*3//recipe.steps
    effective = bool(sum(doses.values()))
    first = effective and not any(e["third"]==third and e["effective"] for e in prev["events"])
    audit = step in {1,recipe.steps//2,recipe.steps} or first
    prior = None
    if audit:
        prior = read_tensor(store.root/prev["file"],prev["sha256"])
        prior["rng"] = rng_state()
    decision_s = time.monotonic()-tic-elapsed
    if recipe.phase=="probe_warmup" and torch.cuda.is_available():
        # Shape tracing every microbatch keeps large amounts of host trace data live.
        # Record one complete real forward/backward. The optimizer is evidenced separately.
        trace_schedule=torch.profiler.schedule(wait=0,warmup=0,active=1,repeat=1)
        with torch.profiler.profile(schedule=trace_schedule,activities=[torch.profiler.ProfilerActivity.CPU,
                              torch.profiler.ProfilerActivity.CUDA], record_shapes=True) as profiler:
            metrics, grads = train_step(m,opt,micro,audit=audit,first_micro_done=profiler.step)
        kernels = [dict(name=x.key,count=x.count,cpu_us=x.cpu_time_total,device_us=x.device_time_total,
                        shapes=x.input_shapes) for x in profiler.key_averages(group_by_input_shape=True)]
        save_json(directory/"profile.json",kernels)
    else:
        metrics, grads = train_step(m,opt,micro,audit=audit)
    require(metrics["before"]==prev["fingerprint"] and metrics["iteration"]==step, "update cursor")
    info = dict(key, sites=len(sites), selection_seq=seq, selected=event["selected"], scores=event["scores"],
                blocks=blocks,sft=metrics["counts"]["sft"], policy_after=policy(m,recipe.base_sha256),
                metrics=metrics, third=third,effective=effective, transitions=sum(x["turn"] for x in sites),
                student_tokens=sum(x["tokens"] for x in sites), visit_s=elapsed, collect_s=decision_s,
                selection_sha256=digest(event), micro_sha256=digest(micro),
                supervision_sha256=checksum(receipt), swap=swap)
    proof = dict(pre=prior,micro=micro,grads=grads,metrics=metrics) if audit else None
    return store.commit(m,opt,prev,info,proof,durable=step==recipe.steps,tau=recipe.tau)


def export_steps(root,recipes):
    """Regenerate the complete main journal from committed pointers. Never append twice."""
    output = []
    identities = set()
    for recipe in recipes:
        recipe.validate()
        require(recipe.phase=="train" and not recipe.local_only and recipe.arm in {"W2+","W3","W4-K","W4-R"},
                "non-matrix export")
        head = load_json(root/"checkpoints"/path_for(recipe)/"commit.json")
        require(head["bind"]==digest(asdict(recipe)), "journal recipe")
        for e in head["events"]:
            idx = (recipe.seed,recipe.arm,e["step"])
            require(idx not in identities, "duplicate step")
            identities.add(idx)
            output.append(canonical({k:e[k] for k in ("lock_sha256","seed","arm","step","teacher",
                "policy_before","policy_after","sites","selected","scores","selection_seq","blocks","sft")}))
    atomic(root/"train/steps.jsonl",lambda f:f.write(("".join(x+"\n" for x in output)).encode()))


def export_adapter(root,recipe,step):
    """Release only A and B tensors. M/J own anonymous mounting and base manifest."""
    ckpt = root/"checkpoints"/path_for(recipe)
    head = load_json(ckpt/"commit.json")
    require(head["bind"]==digest(asdict(recipe)) and 0<step<=head["step"],"committed adapter")
    rec = head["events"][step-1]
    path = ckpt / f"verified/{step}.pt"
    if not path.exists():
        path = ckpt / f"slot{step%2}.pt"
    saved = read_tensor(path,rec["checkpoint_sha256"])
    require(saved["step"]==step and saved["bind"]==head["bind"] and
            digest([recipe.base_sha256,fingerprint(saved["weights"])])==rec["policy_after"], "adapter policy")
    return adapter(ckpt/f"export/{step}/adapter.safetensors",saved["weights"])
