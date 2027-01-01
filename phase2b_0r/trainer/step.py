"""Model-side adapter for sealed v3.3 ordinary microbatches. No orchestration or external I/O."""
import copy
import hashlib
import math
import random
import time
import torch
from torch.nn import functional as F
from torch.utils.checkpoint import checkpoint
from .targets import canonical,check,digest,need
from .alloc import allocate


def params(m):
    ps={n:p for n,p in m.named_parameters() if p.requires_grad}
    names={n[:-1] for n in ps}
    need(names and set(ps)=={prefix+s for prefix in names for s in ("A","B")} and
         all(prefix.endswith(".lora_") for prefix in names) and
         all(p.dtype==torch.float32 and p.ndim==2 for p in ps.values()) and
         all(ps[prefix+"A"].shape[0]==ps[prefix+"B"].shape[1] for prefix in names),"LoRA parameters")
    return ps


def optimizer(m):
    return torch.optim.AdamW(list(params(m).values()),lr=1e-4,betas=(.9,.999),eps=1e-8,
                             weight_decay=0,foreach=False,fused=False)


def fingerprint(weights):
    h=hashlib.sha256()
    for name,p in sorted(weights.items()):
        h.update(canonical([name,list(p.shape),str(p.dtype)]).encode())
        h.update(p.detach().cpu().contiguous().view(torch.uint8).numpy())
    return h.hexdigest()


def _cpu(x):
    if torch.is_tensor(x):
        return x.detach().to("cpu",copy=True)
    if isinstance(x,dict):
        return {k:_cpu(v) for k,v in x.items()}
    if isinstance(x,list):
        return [_cpu(v) for v in x]
    return copy.deepcopy(x)


def capture(m,opt):
    ps=params(m)
    dev=next(iter(ps.values())).device
    return dict(weights=_cpu(ps),optimizer=_cpu(opt.state_dict()),training=m.training,
                python=random.getstate(),cpu=torch.get_rng_state(),
                cuda=torch.cuda.get_rng_state(dev) if dev.type=="cuda" else None)


@torch.no_grad()
def restore(m,opt,s):
    ps=params(m)
    need(list(ps)==list(s["weights"]),"restore layout")
    for n,p in ps.items():
        need(s["weights"][n].shape==p.shape and s["weights"][n].dtype==p.dtype,"restore shape")
        p.copy_(s["weights"][n])
    opt.load_state_dict(copy.deepcopy(s["optimizer"]))
    opt.zero_grad(set_to_none=True)
    m.train(s["training"])
    random.setstate(s["python"])
    torch.set_rng_state(s["cpu"])
    if s["cuda"] is not None:
        torch.cuda.set_rng_state(s["cuda"],next(iter(ps.values())).device)


def causal_sum(m,row):
    """Sum unnormalized losses using the hidden state immediately before each target."""
    check(row)
    use=row["use"]
    need(use and use==sorted(set(use)) and all(type(i) is int for i in use)
         and set(use)<=set(row["positions"]),"CE positions")
    device=next(iter(params(m).values())).device
    ids=torch.tensor([row["ids"]],device=device,dtype=torch.long)
    use=torch.tensor(row["use"],device=device,dtype=torch.long)
    hidden=m.model(input_ids=ids,use_cache=False).last_hidden_state[0]
    def objective(h,y):
        return F.cross_entropy(m.lm_head(h).float(),y,reduction="sum")
    losses=[]
    for pos in use.split(64):
        h,y=hidden.index_select(0,pos-1),ids[0,pos]
        losses.append(checkpoint(objective,h,y,use_reentrant=False))
    return torch.stack(losses).sum()


def _validate(batch,expected):
    need(digest(batch)==expected,"batch digest")
    x=batch["micro"]
    ordinary=[r for r in x if r["tag"]=="S"]
    teacher=[r for r in x if r["tag"]=="T"]
    need(ordinary and x==ordinary+teacher and len(teacher)<=2,"micro order")
    for r in x:
        check(r)
        use=r["use"]
        need(use and all(type(i) is int for i in use) and use==sorted(set(use))
             and set(use)<=set(r["positions"]),"target mismatch")
    rows=batch["slots"]
    need((batch["arm"]=="A" and not rows and not teacher and batch["spent"]==0) or
         (batch["arm"] in ("B","C","D","E") and len(rows)==2),"arm")
    offsets=allocate(batch["mode"],batch["step"],batch["spent"],[s["m"] for s in rows]) if rows else []
    for i,(s,a) in enumerate(zip(rows,offsets,strict=True)):
        need(s["slot"]==i and s["offsets"]==a and len(a)==s["k"] and
             len(s["displaced"])==s["k"] and len(s["refill"])+s["k"]==64,"slot")
    for r,s in zip(teacher,[s for s in rows if s["k"]],strict=True):
        need(r["source"]==s["slot"] and s["m"]==len(r["positions"]) and
             r["use"]==s["use"]==[r["positions"][j] for j in s["offsets"]],"teacher offsets")
    need(sum(len(r["use"]) for r in ordinary)==batch["sft"] and
         sum(len(r["use"]) for r in teacher)==batch["k"] and
         batch["sft"]+batch["k"]==1024,"denominator")


def norm(g):
    return torch.stack([v.float().norm() for v in g.values()]).norm().item()


def diff(a,b):
    return {n:x-b[n] for n,x in a.items()}


def effective(a,b):
    return math.hypot(*[(2*(a[n[:-1]+"B"]@x-b[n[:-1]+"B"]@b[n])).norm().item()
                         for n,x in a.items() if n.endswith(".lora_A")])


def update(m,opt,batch,batch_sha256,expected_fingerprint,*,lam=1):
    """Apply exactly one real AdamW step. Return private snapshots, not a durable commit."""
    _validate(batch,batch_sha256)
    ps=params(m)
    need(type(lam) is int and lam in (0,1) and fingerprint(ps)==expected_fingerprint,"policy")
    need(isinstance(opt,torch.optim.AdamW) and len(opt.param_groups)==1,"optimizer")
    g=opt.param_groups[0]
    need(list(map(id,g["params"]))==list(map(id,ps.values())) and g["lr"]==1e-4 and
         tuple(g["betas"])==(.9,.999) and g["eps"]==1e-8 and g["weight_decay"]==0 and
         not any(g.get(k) for k in ("amsgrad","maximize","foreach","fused")),"optimizer group")
    prior=batch["step"]-1
    need((not opt.state if prior==0 else set(opt.state)==set(ps.values()) and
          all(v["step"].item()==prior for v in opt.state.values())),"optimizer cursor")
    start=time.monotonic()
    dev=next(iter(ps.values())).device
    if dev.type=="cuda":
        torch.cuda.reset_peak_memory_stats(dev)
    saved=capture(m,opt)
    def grads():
        need(all(p.grad is not None for p in ps.values()),"disconnected LoRA")
        return {n:p.grad.detach().clone() for n,p in ps.items()}
    try:
        m.train()
        opt.zero_grad(set_to_none=True)
        sft=None
        losses={"S":0.,"T":0.}
        tokens=0
        for r in batch["micro"]:
            tag=r["tag"]
            if tag=="T" and sft is None:
                sft=grads()
            loss=causal_sum(m,r)/1024
            need(torch.isfinite(loss).item(),"nonfinite CE")
            losses[tag]+=loss.item()
            (loss*(lam if tag=="T" else 1)).backward()
            tokens+=len(r["ids"])
            del loss
        full=grads()
        sft=full if sft is None else sft
        teacher=diff(full,sft)
        gnorm=torch.nn.utils.clip_grad_norm_(list(ps.values()),1.,foreach=False,error_if_nonfinite=True)
        clipped=grads()
        opt.step()
        need(all(torch.isfinite(p).all() and opt.state[p]["step"].item()==batch["step"] and
                 all(opt.state[p][k].dtype==torch.float32 and torch.isfinite(opt.state[p][k]).all()
                     for k in ("exp_avg","exp_avg_sq")) for p in ps.values()),"invalid Adam state")
        opt.zero_grad(set_to_none=True)
        post=capture(m,opt)
        after=fingerprint(post["weights"])
        need(after!=expected_fingerprint,"no update")
        metrics=dict(before=expected_fingerprint,after=after,iteration=batch["step"],lam=lam,
                     counts=dict(sft=batch["sft"],teacher_tokens=batch["k"]),losses=losses,
                     forward_tokens=tokens,backward_tokens=tokens,preclip=gnorm.item(),
                     postclip=norm(clipped),clip_coefficient=min(1.,1/(gnorm.item()+1e-6)),
                     teacher_grad=norm(teacher),sft_grad=norm(sft),
                     effective_delta=effective(post["weights"],saved["weights"]),
                     seconds=time.monotonic()-start,
                     peak_bytes=torch.cuda.max_memory_allocated(dev) if dev.type=="cuda" else None)
        return dict(batch_sha256=batch_sha256,pre=saved,post=post,metrics=metrics,
                    grads=_cpu(dict(preclip=full,postclip=clipped,sft=sft,teacher=teacher)))
    except BaseException:
        restore(m,opt,saved)
        raise


def replay(m,opt,batch,original,atol):
    """Same inputs and denominator on all branches. Restore caller's state unconditionally."""
    need(type(atol) in (int,float) and math.isfinite(atol) and atol>=0 and
         batch["k"]>0 and original["metrics"]["lam"]==1,"no replay target")
    saved=capture(m,opt)
    try:
        runs=[]
        for weight in (1,1,0):
            restore(m,opt,original["pre"])
            runs.append(update(m,opt,batch,original["batch_sha256"],original["metrics"]["before"],lam=weight))
        a,b,c=runs
        def gd(x):
            return norm(diff(a["grads"]["preclip"],x["grads"]["preclip"]))
        def ed(x):
            return effective(a["post"]["weights"],x["post"]["weights"])
        gt,et=max(atol,5*gd(b)),max(atol,5*ed(b))
        ok=gd(c)>gt and ed(c)>et and gd(original)<=gt and ed(original)<=et
        return dict(lam=[1,1,0],runs=runs,gradient_noise=gd(b),teacher_grad=gd(c),
                    effective_shift=ed(c),repeat_noise=ed(b),grad_threshold=gt,threshold=et,
                    saved_gradient_error=gd(original),saved_effective_error=ed(original),
                    verdict="ABOVE_NOISE" if ok else "UNPROVEN",engineering_only=True)
    finally:
        restore(m,opt,saved)
