"""Batch-one causal objectives. The only mutation of live parameters is AdamW.step."""
import math
import time
import torch
from torch.nn import functional as F

from .student import digest, fingerprint, require, trainable


def optimizer(m):
    params = trainable(m)
    require(params and {n for n,p in m.named_parameters() if p.requires_grad} == set(params)
            and all(p.dtype == torch.float32 for p in params.values()), "frozen base")
    return torch.optim.AdamW(list(params.values()), lr=1e-4, betas=(0.9,0.999), eps=1e-8,
                             weight_decay=0, foreach=False, fused=False)


def snapshot(m):
    return {k:v.detach().cpu().clone() for k,v in trainable(m).items()}


def policy(m, base):
    return digest([base, fingerprint(trainable(m))])


def gradients(m):
    return {k:p.grad.detach().clone() if p.grad is not None else torch.zeros_like(p)
            for k,p in trainable(m).items()}


def norm(g):
    return torch.stack([v.float().norm() for v in g.values()]).norm().item()


def diff(a,b):
    return {k:a[k] - b[k] for k in a}


def cosine(a,b):
    mag = norm(a)*norm(b)
    if not mag:
        return None
    return sum((a[k].float()*b[k].float()).sum().item() for k in a) / mag


def effective_difference(a,b):
    """Frobenius distance in 2BA, independent of the rank-space parameterization."""
    per_module = {}
    for key in a:
        if key.endswith(".lora_A"):
            other = key[:-1] + "B"
            delta = 2 * (a[other].float() @ a[key].float() - b[other].float() @ b[key].float())
            per_module[key] = delta.norm().item()
    require(per_module, "no LoRA pair")
    return dict(by_matrix=per_module, total=math.hypot(*per_module.values()))


def check_mask(r, idx):
    require(idx and idx == sorted(set(idx)) and set(idx) <= set(r["positions"]) and
            min(idx) >= r["prompt_len"] > 0 and max(idx) < len(r["ids"]) - 1, "causal mask")


def causal_sum(m, row, idx):
    """Full independent prefix, gather hidden states at target-1 before the LM head."""
    check_mask(row, idx)
    dev = next(iter(trainable(m).values())).device
    ids = torch.tensor([row["ids"]], device=dev)
    at = torch.tensor(idx, device=dev)
    # A single backbone pass. Checkpoint each vocabulary projection for bounded peak memory.
    hidden = m.model(input_ids=ids, use_cache=False).last_hidden_state[0]

    def projected(x, y):
        return F.cross_entropy(m.lm_head(x).float(), y, reduction="sum")

    pieces = []
    for pos in at.split(64):
        args = (hidden.index_select(0, pos-1), ids[0,pos])
        if torch.is_grad_enabled():
            from torch.utils.checkpoint import checkpoint
            pieces.append(checkpoint(projected, *args, use_reentrant=False))
        else:
            pieces.append(projected(*args))
    return torch.stack(pieces).sum()


def candidate_objectives(z_student, z_teacher, temperature=1.):
    require(temperature == 1. and z_student.ndim == 1 and 2 <= len(z_student) <= 4, "candidate shape")
    teacher = torch.as_tensor(z_teacher, dtype=torch.float32, device=z_student.device).detach()
    require(teacher.shape == z_student.shape and torch.isfinite(teacher).all(), "whitebox scores")
    target = F.log_softmax(teacher/temperature, dim=0)
    lp = F.log_softmax(z_student.float()/temperature, dim=0)
    soft = (target.exp()*(target-lp)).sum()*temperature**2
    # Rows sorted by canonical UTF8 bytes before scoring. argmax picks the first tie.
    hard = -lp[teacher.argmax()]
    return soft, hard, target, lp


def candidate_backward(m, group, lam):
    rows, tag = group["candidates"], group["tag"]
    require(len({r["action_sha256"] for r in rows}) == len(rows), "duplicate candidates")
    for r in rows:
        require(r["positions"] == list(range(r["prompt_len"], len(r["ids"])-1)) and
                r["action_bytes"] > 0, "candidate boundary")
    def one(r):
        return -causal_sum(m, r, r["positions"]) / r["action_bytes"]
    # Form the exact VJP one microbatch at a time. No simultaneous candidate graphs.
    with torch.no_grad():
        values = torch.stack([one(r) for r in rows])
    leaf = values.detach().requires_grad_()
    soft, hard, target, lp = candidate_objectives(leaf, group["z"])
    soft_d, = torch.autograd.grad(soft, leaf, retain_graph=True)
    hard_d, = torch.autograd.grad(hard, leaf)
    before = gradients(m)
    gs = {k:torch.zeros_like(v) for k,v in before.items()}
    gh = {k:torch.zeros_like(v) for k,v in before.items()}
    params = list(trainable(m).values())
    for i,r in enumerate(rows):
        z = one(r)
        require(torch.isclose(z.detach(), values[i], rtol=1e-5, atol=1e-6), "candidate drift")
        dz = torch.autograd.grad(z, params)
        for k, d in zip(before, dz):
            gs[k].add_(d*soft_d[i])
            gh[k].add_(d*hard_d[i])
    chosen = gs if tag == "O-soft" else gh
    for k,p in trainable(m).items():
        p.grad = before[k] + chosen[k]*(lam*64/1024)
    tokens = sum(len(r["ids"]) for r in rows)
    stats = dict(source=group["source"], soft=soft.item(), hard=hard.item(), temperature=1.,
                 n=len(rows), label_bits=math.ceil(math.log2(len(rows))),
                 candidate_bytes=sum(r["action_bytes"] for r in rows),
                 forward_tokens=2*tokens, backward_tokens=tokens,
                 scored_tokens=sum(len(r["positions"]) for r in rows),
                 z_student=values.tolist(), z_teacher=group["z"],
                 entropy_teacher=-(target.exp()*target).sum().item(),
                 entropy_student=-(lp.exp()*lp).sum().item(),
                 rank_flip=target.argmax().item()!=lp.argmax().item(),
                 grad_cosine=cosine(gs,gh), soft_grad=norm(gs), hard_grad=norm(gh))
    return stats, (soft if tag == "O-soft" else hard).item()*64/1024


def train_step(m, opt, micro, lam=1, audit=False, first_micro_done=None):
    require(lam in (0,1), "lambda")
    require(micro and micro[0]["tag"] == "S" and
            sum(len(x["use"]) if x["tag"] in {"S","T"} else 64 for x in micro) == 1024,
            "supervision denominator")
    params = trainable(m)
    before = fingerprint(params)
    device = next(iter(params.values())).device
    if device.type == "cuda":
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
    started = time.monotonic()
    m.train()
    opt.zero_grad(set_to_none=True)
    counts = dict(sft=0, teacher_tokens=0, candidate_weight=0)
    losses = {"S":0., "T":0., "O-soft":0., "O-hard":0.}
    sft, candidates = None, []
    fwd = bwd = 0
    for micro_index,r in enumerate(micro):
        tag = r["tag"]
        require(tag in losses and not (tag == "S" and sft is not None), "micro order")
        if tag != "S" and sft is None:
            sft = gradients(m)
        if tag in {"S","T"}:
            positions = r["use"]
            loss = causal_sum(m, r, positions) / 1024
            require(torch.isfinite(loss).item(), "nonfinite CE")
            losses[tag] += loss.item()
            (loss * (lam if tag == "T" else 1)).backward()
            counts["sft" if tag == "S" else "teacher_tokens"] += len(positions)
            fwd += len(r["ids"])
            bwd += len(r["ids"])
            del loss
        else:
            result, value = candidate_backward(m,r,lam)
            require(math.isfinite(value), "nonfinite candidate loss")
            losses[tag] += value
            counts["candidate_weight"] += 64
            candidates.append(result)
            fwd += result["forward_tokens"]
            bwd += result["backward_tokens"]
        if micro_index==0 and first_micro_done is not None:
            first_micro_done()
    require(sum(counts.values()) == 1024 and all(p.grad is not None for p in params.values()), "missing gradient")
    raw = gradients(m)
    if sft is None:
        sft = raw
    teacher = diff(raw, sft)
    norm_before = torch.nn.utils.clip_grad_norm_(list(params.values()), 1., error_if_nonfinite=True,
                                                 foreach=False)
    clipped = gradients(m)
    norm_after = norm(clipped)
    opt.step()
    require(all(torch.isfinite(p).all().item() for p in params.values()), "nonfinite update")
    after = fingerprint(params)
    require(after != before, "unchanged policy")
    iteration = {int(opt.state[p]["step"]) for p in params.values()}
    require(len(iteration) == 1 and all(opt.state[p][k].dtype == torch.float32
           and torch.isfinite(opt.state[p][k]).all() for p in params.values()
           for k in ("exp_avg","exp_avg_sq")), "Adam moments")
    stats = dict(before=before, after=after, counts=counts, losses=losses, candidates=candidates,
                 preclip=norm_before.item(), postclip=norm_after, sft_grad=norm(sft),
                 teacher_grad=norm(teacher), nonfinite=False, lam=lam, iteration=iteration.pop(),
                 lr=opt.param_groups[0]["lr"], forward_tokens=fwd, backward_tokens=bwd,
                 seconds=time.monotonic()-started,
                 peak=torch.cuda.max_memory_allocated() if device.type=="cuda" else None)
    proof = None
    if audit:
        proof = {k:{n:v.cpu() for n,v in g.items()} for k,g in
                 [("preclip",raw), ("postclip",clipped), ("teacher",teacher)]}
    opt.zero_grad(set_to_none=True)
    return stats, proof
