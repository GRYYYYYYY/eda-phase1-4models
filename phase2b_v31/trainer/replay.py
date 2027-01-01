"""Offline engineering replay helpers. E must still implement independent checks."""
import math
import torch

from .online import probe_logits
from .store import read_tensor, restore_state, rng_restore, rng_state
from .student import fingerprint, require
from .update import (cosine, diff, effective_difference, gradients, norm, optimizer,
                     snapshot, train_step, causal_sum)


def replay(m, path, sha, bind, atol):
    require(math.isfinite(atol) and atol>=0, "absolute tolerance")
    proof = read_tensor(path,sha)
    start, micro = proof["pre"], proof["micro"]
    opt = optimizer(m)
    deltas, gradients_full, probs = [], [], []
    target = next((r for r in micro if r["tag"]!="S"),micro[0])
    row = target["candidates"][0] if "candidates" in target else target
    index = row.get("use",row["positions"])[0]
    for lam in (1,1,0):
        restore_state(m,opt,start,bind)
        metrics,grads = train_step(m,opt,micro,lam=lam,audit=True)
        require(metrics["counts"]==proof["metrics"]["counts"],"mask changed in replay")
        deltas.append(snapshot(m))
        gradients_full.append(grads["preclip"])
        probs.append(probe_logits(m,row["ids"][:index]).softmax(-1)[row["ids"][index]].item())
    noise = effective_difference(deltas[0],deltas[1])
    signal = effective_difference(deltas[0],deltas[2])
    g_noise = norm(diff(*gradients_full[:2]))
    g_signal = norm(diff(gradients_full[0],gradients_full[2]))
    ref_error = effective_difference(deltas[0],proof["post"]["weights"])["total"]
    ref_gradient = norm(diff(gradients_full[0],proof["grads"]["preclip"]))
    threshold = max(atol,5*noise["total"])
    grad_threshold = max(atol,5*g_noise)
    ok = (signal["total"] > threshold and g_signal > grad_threshold and
          ref_error <= threshold and ref_gradient <= grad_threshold)
    return dict(teacher_grad=g_signal, gradient_noise=g_noise, effective_shift=signal,
                repeat_noise=noise, saved_effective_error=ref_error, saved_gradient_error=ref_gradient,
                probabilities=probs, grad_threshold=grad_threshold, threshold=threshold,
                unchanged=probs[0]==probs[2], verdict="ABOVE_NOISE" if ok else "UNPROVEN")


def precision_probe(m, row):
    """Run separately on each resident base with the same adapter and fixed input."""
    m.eval()
    m.zero_grad(set_to_none=True)
    ids = row["ids"]
    idx = row["positions"][:64]
    before = rng_state()
    loss = causal_sum(m,row,idx)/len(idx)
    loss.backward()
    g = {k:v.cpu() for k,v in gradients(m).items()}
    m.zero_grad(set_to_none=True)
    logits = torch.stack([probe_logits(m, ids[:i]) for i in idx[:4]])
    rng_restore(before)
    return dict(adapter=fingerprint(snapshot(m)), tokens=ids, positions=idx, logits=logits,
                loss=loss.item(), gradient=g)


def compare_probes(a,b):
    require(a["adapter"]==b["adapter"] and a["tokens"]==b["tokens"] and
            a["positions"]==b["positions"], "unpaired probes")
    return dict(ce=[a["loss"],b["loss"]], top1=(a["logits"].argmax(-1)==
                b["logits"].argmax(-1)).float().mean().item(),
                cosine=cosine(a["gradient"],b["gradient"]))
