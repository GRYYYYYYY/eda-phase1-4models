"""Freeze visits, select, then collect feedback. No HTTP, credentials or retry loop."""
import copy
from decimal import Decimal
import gc
import collections
import hashlib
import math
import random
import time

import torch

from .slots import TOOLS, encode, inspect_attempt, parse
from .store import load_json, once, rng_restore, rng_state, save_json
from .student import PLE, canonical, decode, digest, fingerprint, prefix, render, require, trainable

D_ARMS = {"W3","W4-K","W4-R","B16-K"}


def stream(*args):
    return int(digest(args)[:16],16)


def sample_seed(key, block, turn=0, candidate=0):
    return stream("sample",key["seed"],key["step"],block,turn,candidate)


def features(i, visible, sample, attempt, u):
    fields = ("source_digest","artifact_source_digest","dependency_digest","artifact_dependency_digest")
    missing = any(visible.get(k) in (None,"","UNKNOWN") for k in fields)
    d = int(not missing and any(visible[a]!=visible[b] for a,b in zip(fields[::2],fields[1::2])))
    f = int(visible.get("public_check") != "PASS")
    r = int(bool(attempt and attempt["action"] in {"EDIT","SUBMIT"}))
    value = .4*u + .3*f + .2*d + .1*r
    return dict(id=i, stratum=i//4, state_sha256=digest(visible),
                student_action_sha256=hashlib.sha256(sample["text"].encode()).hexdigest(),
                U=u,F=f,D=d,D_missing=missing,R=r,score=value)


def selection(key, visits, plan):
    scores = [v["score"] for v in visits]
    seed = stream("draw",key["seed"],key["step"])
    rng = random.Random(seed)
    draw = critical = selected = []
    if visits:
        require(len(visits) == len({x["state_sha256"] for x in visits}) == 8, "independent visits")
        draw = [rng.randrange(j,j+4) for j in (0,4)]
        critical = [max(range(j,j+4),key=scores.__getitem__) for j in (0,4)]
        selected = {"W3":list(range(8)), "W4-R":draw}.get(key["arm"],critical)
    return dict(key=key, visits=visits, scores=scores, draw=draw, critical=critical, draw_seed=seed,
                selected=selected, sft_plan_sha256=digest(plan))


class Visits:
    def __init__(self,m,t,verify,limit,cap,sampler=decode):
        self.m, self.t, self.verify = m,t,verify
        self.limit, self.cap, self.sample = limit,cap,sampler

    def draw(self, visible, seed):
        return self.sample(self.m,self.t,prefix(self.t,visible),seed,self.cap,self.limit)

    def visit(self, key, i, start, directory):
        """One public operation before the decision point when the student actually asks."""
        row = start
        path = directory / f"site{i}.json"
        prior = load_json(path) if path.exists() else None
        trajectory = []
        for turn in range(2):
            v = row["visible"]
            seed = sample_seed(key,i,turn)
            if prior is not None:
                sample = prior["trajectory"][turn]["sample"]
                require(sample["seed"] == seed and sample["prefix_sha256"] == digest(prefix(self.t,v)), "visit drift")
            else:
                sample = self.draw(v,seed)
            act, u = inspect_attempt(self.t,sample)
            result = self.verify(row,sample["text"])
            record = dict(sample=sample, state_sha256=digest(v), valid=result["valid"],
                          passed=result["passed"], reason=result["reason"], unsafe=result["unsafe"],
                          receipt=result["receipt"], after=digest(result["visible"]))
            trajectory.append(record)
            if turn or not act or act["action"] not in (*TOOLS,"EDIT") or result["visible"] == v:
                break
            row = dict(row, visible=result["visible"])
        info = features(i,v,sample,act,u)
        site = dict(key=key,row_id=start["id"],visible=v,trajectory=trajectory,visit=info)
        if prior is None:
            once(path,site)
        else:
            # A freshly replayed CAD receipt can differ in elapsed time or run id.
            def stable(x):
                return dict(x,trajectory=[dict(item,receipt=None) for item in x["trajectory"]])
            require(digest(stable(site)) == digest(stable(prior)), "tool replay changed state")
        return dict(row=row, attempt=sample["text"], action=act, info=info, turn=turn,
                    valid=result["valid"], passed=result["passed"], tokens=sum(x["sample"]["tokens"] for x in trajectory))

    def label(self, site, action, status):
        if status != "ok":
            return dict(status=status), {}
        result = self.verify(site["row"], action)
        evidence = {k:v for k,v in result.items() if k != "visible"}
        evidence.update(repeated=(site["action"] == action), student_pass=site["passed"],
                        corrected=not site["passed"] and result["passed"])
        if not result["valid"]:
            return dict(status="rejected"), evidence
        return encode(self.t, site["row"]["visible"],action,self.limit), evidence

    def private(self, key, site, extra):
        """P+ and P0 use the very same model and template. No privileged text is returned."""
        view = dict(visible=site["row"]["visible"], attempt=site["attempt"],
                    task="Give a single replacement action for this same state.")
        if extra:
            require(set(extra) <= {"first_mismatch","dependency_chain"}, "private schema")
            view["diagnostic"] = extra
        p = render(self.t,canonical(view))
        if len(p) >= self.limit:
            return dict(status="view_overflow"),dict(context=len(p),tokens=0)
        seed = sample_seed(key,site["info"]["id"],site["turn"],4)
        sample = self.sample(self.m,self.t,p,seed,self.cap,self.limit)
        receipt = dict(context=len(p), tokens=sample["tokens"], seed=seed, private=bool(extra))
        try:
            action = parse(sample["text"])
        except (ValueError,TypeError,RecursionError):
            return dict(status="invalid"), receipt
        strings = canonical(action)
        if any(k in strings for k in ("diagnostic","first_mismatch","dependency_chain","P_CANARY_")):
            return dict(status="leak"), receipt
        label, ev = self.label(site,action,"ok")
        # Persist only an ordinary-view label and verifier metadata.
        return label, dict(receipt, **ev)

    def candidates(self,key,site):
        i = site["info"]["id"]
        v = site["row"]["visible"]
        raw = [site["attempt"]]
        draws = []
        for j in range(1,4):
            sample = self.draw(v, sample_seed(key,i,site["turn"],j))
            draws.append(sample)
            raw.append(sample["text"])
        results, labels = {}, {}
        for s in raw:
            try:
                a = parse(s)
            except (ValueError,TypeError,RecursionError):
                continue
            text = canonical(a)
            if text in results:
                continue
            verdict = self.verify(site["row"],a)
            results[text] = {k:v for k,v in verdict.items() if k != "visible"}
            if verdict["valid"]:
                labels[text] = encode(self.t,v,a,self.limit,candidate=True)
        evidence = dict(draws=draws, results=results, unique=len(results), qualified=len(labels))
        if len(labels)<2 or any(r["status"]!="ok" for r in labels.values()):
            return None, None, evidence
        texts = sorted(labels,key=lambda s:s.encode())
        group = dict(id=i,visible=v,candidates=texts)
        return group, [labels[text] for text in texts], evidence


def remote(site, key, seq, directory, ask):
    """A prior intent changes the operation to a lookup, even with a missing receipt."""
    i = site["info"]["id"]
    request = dict(key=key,id=i,selection_seq=seq,visible=site["row"]["visible"],
                   attempt=site["attempt"], state_sha256=site["info"]["state_sha256"],
                   student_action_sha256=site["info"]["student_action_sha256"])
    first = once(directory/f"intent{i}.json",request)
    path = directory/f"receipt{i}.json"
    if not path.exists():
        receipt = ask(copy.deepcopy(dict(request,recover_only=not first)))
        required = {"status","event_id","send_seq","action","paid_cny","pending_upper_cny"}
        require(set(receipt) == required and receipt["event_id"] and receipt["status"], "receipt")
        send = receipt["send_seq"]
        require((send is None and receipt["status"]!="ok") or (type(send) is int and send>seq), "preselection call")
        for k in ("paid_cny","pending_upper_cny"):
            x = Decimal(receipt[k])
            require(x.is_finite() and x>=0, "receipt amount")
        if receipt["status"] == "ok":
            parse(canonical(receipt["action"]))
        else:
            require(receipt["action"] is None, "rejected response retained")
        once(path, dict(request_sha256=digest(request),result=receipt))
    saved = load_json(path)
    require(saved["request_sha256"] == digest(request), "response identity")
    return saved["result"]


@torch.no_grad()
def probe_logits(m, p):
    m.eval()
    device = next(iter(trainable(m).values())).device
    ids = torch.tensor([p], device=device)
    return m(input_ids=ids, use_cache=False, logits_to_keep=1).logits[0,-1].detach().cpu().float()


def move(m, opt, device):
    # Keep the PLE table on the host even on restoration.
    old = trainable(m)
    for name, module in m.named_modules():
        if name != PLE:
            module._apply(lambda v:v.to(device),recurse=False)
    new = trainable(m)
    remap = {p:new[k] for k,p in old.items()}
    for group in opt.param_groups:
        group["params"] = [remap[p] for p in group["params"]]
    opt.state = collections.defaultdict(dict,{remap[k]:v for k,v in opt.state.items()})
    for values in opt.state.values():
        for k,v in values.items():
            if torch.is_tensor(v) and k != "step":
                values[k] = v.to(device)
    require(set(opt.state) <= set(trainable(m).values()), "optimizer detached")


@torch.no_grad()
def swap(m,opt,p,groups,score,path):
    dev = next(iter(trainable(m).values())).device
    before, rng = fingerprint(trainable(m)), rng_state()
    logits = probe_logits(m,p)
    once(path.with_name("swap_probe.json"),dict(before=before,prefix_sha256=digest(p),logits=fingerprint({"p":logits})))
    start = time.monotonic()
    if dev.type=="cuda":
        move(m,opt,"cpu")
        gc.collect()
        torch.cuda.empty_cache()
        require(not any(t.is_cuda for t in list(m.parameters())+list(m.buffers())), "resident student")
    load = time.monotonic()
    out = score(copy.deepcopy(groups))
    require(len(out)==len(groups), "score count")
    for g,z in zip(groups,out):
        require(z["id"]==g["id"] and z["candidates"]==g["candidates"] and z["receipt"]
                and type(z["tokens"]) is int and z["tokens"]>0
                and len(g["candidates"])==len(z["z"]) and all(math.isfinite(x) and x<=0 for x in z["z"]),
                "teacher action alignment")
    once(path,dict(input_sha256=digest(groups),scores=out))
    scored = time.monotonic()
    if dev.type=="cuda":
        gc.collect()
        torch.cuda.empty_cache()
        move(m,opt,dev)
    rng_restore(rng)
    require(fingerprint(trainable(m)) == before and torch.equal(logits,probe_logits(m,p)), "swap drift")
    elapsed = dict(offload_s=load-start, ori_s=scored-load, restore_s=time.monotonic()-scored)
    return out,elapsed
def collect(engine, opt, sites, event, seq, directory, hooks):
    key = event["key"]
    arm = key["arm"]
    labels, blocks = {}, []
    groups, rows, times = [], {}, {}
    seen = set()
    for i in event["selected"]:
        site = sites[i]
        start = time.monotonic()
        meta = dict(id=i, send_seq=None)
        if arm in D_ARMS:
            receipt = remote(site,key,seq,directory,hooks["ask"])
            require(receipt["event_id"] not in seen, "duplicate receipt")
            seen.add(receipt["event_id"])
            meta.update({k:v for k,v in receipt.items() if k!="action"})
            meta["request_s"] = time.monotonic()-start
            label, proof = engine.label(site,receipt["action"],receipt["status"])
        elif arm in {"P+","P0"}:
            extra = hooks["privileged"](site["row"]) if arm=="P+" else {}
            meta.update(extra_seconds=time.monotonic()-start,extra_missing=arm=="P+" and not extra)
            label, proof = engine.private(key,site,extra)
        elif arm in {"O-hard","O-soft"}:
            group, bank, proof = engine.candidates(key,site)
            label = dict(status="insufficient")
            if group:
                groups.append(group)
                rows[i] = bank
        else:
            raise ValueError("unknown online source")
        labels[i] = label
        meta.update(reason=label["status"],accepted=label["status"]=="ok",duration=time.monotonic()-start)
        blocks.append(meta)
        if not (directory/f"verification{i}.json").exists():
            once(directory/f"verification{i}.json",proof)
    if groups:
        once(directory/"candidates.json",dict(key=key,groups=groups,masks={str(k):v for k,v in rows.items()}))
        path = directory/"scores.json"
        if path.exists():
            saved = load_json(path)
            require(saved["input_sha256"]==digest(groups), "candidate replay")
            probe = load_json(path.with_name("swap_probe.json"))
            p = prefix(engine.t,groups[0]["visible"])
            current = probe_logits(engine.m,p)
            require(probe == dict(before=fingerprint(trainable(engine.m)),prefix_sha256=digest(p),
                                  logits=fingerprint({"p":current})), "cold swap probe")
            scores = saved["scores"]
            times["recovered"] = True
        else:
            scores,times = swap(engine.m,opt,prefix(engine.t,groups[0]["visible"]),groups,hooks["score"],path)
        for group,z in zip(groups,scores,strict=True):
            i = group["id"]
            labels[i] = dict(status="ok", candidates=rows[i], z=z["z"])
            next(b for b in blocks if b["id"]==i).update(
                accepted=True,reason="ok",forward_tokens=z["tokens"],receipt=z["receipt"])
    return labels,blocks,times
