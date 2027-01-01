"""Development-only experiments. Keep these artifacts disjoint from formal arms."""
from collections import Counter
import time

import torch

from .online import probe_logits, stream
from .slots import inspect_attempt
from .store import load_json, once
from .student import decode, digest, fingerprint, prefix, require, trainable


def calibration(m,t,dev,order,commitment,root,base_sha256,verify,limit=2048,cap=512,sampler=decode):
    """Generate once per committed site. C owns payloads, pairing and all provider traffic."""
    require(len(order)==len(set(order))==96 and digest(order)==commitment, "development commitment")
    rows=[dev[i] for i in order]
    require(all(x["partition"]=="dev" for x in rows) and len({r["project"] for r in rows})>=2
            and len({digest(r["visible"]) for r in rows})==96 and
            Counter(r["kind"] for r in rows)=={"edit":48,"hold":24,"rebuild":24}, "development split")
    adapter=fingerprint(trainable(m))
    identity=digest([adapter,base_sha256,order,[digest(r["visible"]) for r in rows],limit,cap])
    once(root/"identity.json",dict(identity=identity,commitment=commitment,adapter=adapter))
    result=[]
    for number,row in enumerate(rows):
        v=row["visible"]
        path=root/f"sample-{number}.json"
        if not path.exists():
            seed=stream("calibration",17,number)
            sample=sampler(m,t,prefix(t,v),seed,cap,limit)
            once(path,dict(identity=identity,id=row["id"],state_sha256=digest(v),sample=sample))
        x=load_json(path)
        require(x["identity"]==identity and x["id"]==row["id"] and x["state_sha256"]==digest(v)
                and x["sample"]["prefix_sha256"]==digest(prefix(t,v)), "calibration input")
        report=root/f"check-{number}.json"
        if not report.exists():
            verdict=verify(row,x["sample"]["text"])
            once(report,{k:v for k,v in verdict.items() if k!="visible"})
        verdict=load_json(report)
        result.append(dict(case_id=row["id"],project=row["project"],kind=row["kind"],visible=v,
                           attempt=x["sample"]["text"],student_pass=verdict["passed"],
                           state_sha256=x["state_sha256"]))
    require(fingerprint(trainable(m))==adapter,"calibration policy drift")
    once(root/"complete.json",dict(identity=identity,sha256=digest(result)))
    return result


def precision_actions(engine,key,rows):
    """Same fixed RNG and ordinary inputs for each precision. No teacher access."""
    from .online import features, sample_seed, selection
    require(len(rows)==8 and all(x["partition"]=="numeric" for x in rows),"probe split")
    start=time.monotonic()
    visits, outputs, inputs, tokens = [], [], [], []
    for i,row in enumerate(rows):
        v=row["visible"]
        sample=engine.draw(v,sample_seed(key,i))
        a,u=inspect_attempt(engine.t,sample)
        visits.append(features(i,v,sample,a,u))
        inputs.append([sample["prefix_sha256"],sample["seed"]])
        outputs.append(digest(a) if a else digest(sample["text"]))
        tokens.append(sample["tokens"])
    return dict(adapter=fingerprint(trainable(engine.m)),inputs=inputs,outputs=outputs,tokens=tokens,
                selected=selection(dict(key,arm="W4-K"),visits,[])["critical"],
                seconds=time.monotonic()-start,
                peak=torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None)


def action_comparison(a,b):
    require(a["inputs"]==b["inputs"] and a["adapter"]==b["adapter"],"probe pairing")
    return dict(flips=sum(i!=j for i,j in zip(a["outputs"],b["outputs"],strict=True)),
                sites=len(a["inputs"]), top_overlap=len(set(a["selected"]) & set(b["selected"])))


def leak_probe(engine,key,sites,extras):
    """Inject a transient marker and swap evidence between two selected dev sites."""
    require(len(extras)==len(sites)==2 and all(x["row"]["partition"]=="probe" for x in sites),
            "development sites only")
    before=[probe_logits(engine.m,prefix(engine.t,x["row"]["visible"])) for x in sites]
    hashes=[]
    for reverse in (False,True):
        labels=[]
        for i,site in enumerate(sites):
            marker="P_CANARY_"+digest([key,i,reverse])[:20]
            extra=dict(first_mismatch=[marker,extras[1-i if reverse else i]])
            label,receipt=engine.private(key,site,extra)
            require(label["status"]!="leak", "private field copied")
            if label["status"]=="ok":
                text=engine.t.model.decode(label["ids"][:-1])
                require(marker not in text,"canary in student context")
            labels.append(digest(label))
        hashes.append(labels)
    after=[probe_logits(engine.m,prefix(engine.t,x["row"]["visible"])) for x in sites]
    unchanged=[torch.equal(a,b) for a,b in zip(before,after)]
    require(all(unchanged), "private evidence changed student features")
    return dict(ordinary_unchanged=unchanged,accepted_action_changed=[a!=b for a,b in zip(*hashes)])
@torch.no_grad()
def text_parity(m, cfg, ids, atol=0.):
    """Share the resident text model with a weightless official multimodal wrapper."""
    from accelerate import init_empty_weights
    from transformers import Qwen4MoeForConditionalGeneration
    with init_empty_weights(include_buffers=False):
        wrapper=Qwen4MoeForConditionalGeneration(cfg)
    wrapper.model.language_model=m.model
    wrapper.lm_head=m.lm_head
    wrapper.eval()
    m.eval()
    dev=next(iter(trainable(m).values())).device
    seq=torch.tensor([ids],device=dev)
    a=m(input_ids=seq,use_cache=False,logits_to_keep=1).logits.float()
    b=wrapper(input_ids=seq,use_cache=False,logits_to_keep=1).logits.float()
    error=(a-b).abs().max().item()
    require(error<=atol,"multimodal text-path mismatch")
    return dict(input_sha256=digest(ids),max_abs=error,tolerance=atol)


@torch.no_grad()
def base_probe(m, ids):
    """Disable LoRA for an isolated probe, restoring the active flags even on failure."""
    from .student import Projection
    active=[x for x in m.modules() if isinstance(x,Projection) and x.enabled]
    require(active,"no active projections")
    try:
        for layer in active:
            layer.enabled=False
        return probe_logits(m,ids)
    finally:
        for layer in active:
            layer.enabled=True
