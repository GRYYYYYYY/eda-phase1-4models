"""E9 standalone post-warmup SFT fallback checker. No access to a model or training implementation."""
import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
from contextlib import contextmanager

NORM_RTOL=5e-5
MOMENT_RTOL=3e-6
CLIP_EPS=1e-6
FP_EPS=2.0**-23
FP_FLOOR=8.0*2.0**-126


class Reject(ValueError):
    pass


def check(condition,code):
    if not condition:
        raise Reject(code)


def number(x):
    check(type(x) in (int,float) and math.isfinite(x),"INVALID_SCALAR")
    return x


def exact(value,n):
    return type(value) is int and value==n


def unique(items):
    obj=dict(items)
    check(len(items)==len(obj),"DUPLICATE_KEY")
    return obj


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False,
                      allow_nan=False).encode("utf8")


def init():
    global torch,load_safe
    os.environ["CUDA_VISIBLE_DEVICES"]=""
    import torch
    from safetensors.torch import load as load_safe
    torch.set_num_threads(1)


@contextmanager
def source(root,filename,digest):
    check(type(digest) is str and re.fullmatch("[0-9a-f]{64}",digest),"BAD_DIGEST")
    fd=os.open(filename,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root)
    with os.fdopen(fd,"rb") as stream:
        def stamp(s):
            return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
        st=os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_size>0,"NOT_REGULAR")
        h=hashlib.sha256()
        for part in iter(lambda:stream.read(1<<20),b''):
            h.update(part)
        check(h.hexdigest()==digest,"FILE_DIGEST")
        stream.seek(0)
        yield stream
        check(stamp(st)==stamp(os.fstat(fd))==stamp(os.stat(filename,dir_fd=root,follow_symlinks=False)),
              "FILE_CHANGED")


def matrix(t,shape=None):
    check(type(t) is torch.Tensor and t.device.type=="cpu" and t.layout==torch.strided and
          t.dtype==torch.float32 and t.ndim==2 and t.numel()>0 and
          (shape is None or t.shape==shape),"MATRIX_FORMAT")
    check(bool(torch.isfinite(t).all()),"NONFINITE_MATRIX")
    return t.detach()


def fingerprint(params):
    h=hashlib.sha256()
    for name in sorted(params):
        t=params[name].detach().contiguous()
        h.update(canonical([name,list(t.shape),str(t.dtype)]))
        h.update(memoryview(t.numpy()).cast("B"))
    return h.hexdigest()


def total(parts):
    value=math.sqrt(math.fsum(parts))
    return number(value)


def norm_sq(t):
    return float(torch.linalg.vector_norm(t,dtype=torch.float64))**2


def same_norm(x,y):
    check(math.isclose(number(x),number(y),rel_tol=NORM_RTOL,abs_tol=FP_FLOOR),"NORM_MISMATCH")


def compare(x,y,relative,code):
    diff=(x-y).abs()
    check(bool((diff<=FP_FLOOR+relative*y.abs()).all()),code)
    return float(diff.max())


def validate_optimizer(opt,names,lr):
    indices=[]
    for group in opt["param_groups"]:
        check(math.isclose(number(group["lr"]),lr,rel_tol=1e-7) and
              tuple(group["betas"])==(.9,.999) and number(group["eps"])==1e-8 and
              number(group["weight_decay"])==0 and
              not group.get("maximize",False) and not group.get("amsgrad",False),"OPTIMIZER_CONFIG")
        ids=group["params"]
        check(all(type(i) is int and 0<=i<len(names) for i in ids),"PARAMETER_NUMBER")
        if "param_names" in group:
            check(group["param_names"]==[names[i] for i in ids],"PARAMETER_NAME")
        indices.extend(ids)
    check(sorted(indices)==list(range(len(names))) and set(opt["state"])==set(indices)
          and all(type(i) is int for i in opt["state"]),"OPTIMIZER_COVERAGE")


def effective_sq(a0,b0,a1,b1,scale):
    """Squared norm of scale times the difference B1 A1 - B0 A0, evaluated in FP64."""
    a0,b0,a1,b1=(x.double() for x in (a0,b0,a1,b1))
    left=torch.cat((b1-b0,b0),dim=1)
    right_t=torch.cat((a1.T,(a1-a0).T),dim=1)
    l=torch.linalg.qr(left,mode="r").R
    r=torch.linalg.qr(right_t,mode="r").R
    return norm_sq((l@r.T)*scale)


def fallback(event,counts):
    arm=event["arm"]
    check(arm in ("P0","O-soft","O-hard"),"ARM")
    check(exact(event["sft"],1024) and exact(counts["sft"],1024) and
          exact(counts["teacher_tokens"],0) and exact(counts["candidate_weight"],0),"SFT_COUNTS")
    check(event.get("teacher") is None and isinstance(event["blocks"],list),"ROUTE")
    seen=set()
    for b in event["blocks"]:
        idx=b["id"]
        check(type(idx) is int and 0<=idx<=7 and idx not in seen,"BLOCK_ID")
        seen.add(idx)
        check(exact(b["targets" if arm=="P0" else "slot_weight"],0) and
              exact(b.get("targets",0),0) and exact(b.get("slot_weight",0),0),"NONZERO_DOSE")
        check(b.get("send_seq") is None,"EXTERNAL_SEND")
    if "selected" in event:
        check(sorted(seen)==sorted(event["selected"]),"BLOCK_ROSTER")
    if "effective" in event:
        check(event["effective"] is False,"EFFECTIVE_FLAG")
    return arm


def calculate(meta,weights,export):
    event=meta["event"]
    metrics=event["metrics"]
    counts=metrics["counts"]
    check(exact(event["step"],1) and exact(metrics["iteration"],1),"FIRST_STEP")
    arm=fallback(event,counts)
    check(metrics["nonfinite"] is False or exact(metrics["nonfinite"],0),"NONFINITE_METRIC")
    lr=number(metrics["lr"])
    check(lr>0 and number(meta["scale"])==2,"UPDATE_CONFIG")
    pre,post=weights["pre"],weights["post"]
    grad=weights["grads"]["preclip"]
    clipped=weights["grads"]["postclip"]
    names=list(pre)
    check(names and all(type(n) is str and n for n in names),"NAMES")
    check(all(set(t)==set(names) for t in (post,grad,clipped,export)),"PARAMETER_COVERAGE")
    pairs=[(a,a[:-1]+"B") for a in names if a.endswith(".lora_A")]
    check(2*len(pairs)==len(names) and all(b in pre for a,b in pairs),"LORA_PAIRS")
    opt=weights["optimizer"]
    validate_optimizer(opt,names,lr)
    n=0
    for p in names:
        old=matrix(pre[p])
        n+=old.numel()
        for d in (post,grad,clipped,export):
            matrix(d[p],old.shape)
    before=fingerprint(pre)
    after=fingerprint(post)
    check(before==metrics["before"] and after==metrics["after"] and before!=after,"WEIGHT_FINGERPRINT")
    check(after==fingerprint(export),"ADAPTER_EXPORT")
    gnorm=total(norm_sq(grad[p]) for p in names)
    cnorm=total(norm_sq(clipped[p]) for p in names)
    check(gnorm>0 and cnorm>0,"NO_GRADIENT")
    same_norm(gnorm,metrics["preclip"])
    same_norm(cnorm,metrics["postclip"])
    coefficient=min(1.,1./(gnorm+CLIP_EPS))
    same_norm(cnorm,gnorm*coefficient)
    delta=[]
    errs={"clip":0.,"first":0.,"second":0.,"post":0.}
    for idx,p in enumerate(names):
        m=opt["state"][idx]
        step=m["step"]
        if type(step) is torch.Tensor:
            check(step.numel()==1 and step.device.type=="cpu","STEP_FORMAT")
            step=step.item()
        check(number(step)==1,"OPTIMIZER_STEP")
        t0=pre[p].double()
        t1=post[p].double()
        g=clipped[p].double()
        errs["clip"]=max(errs["clip"],compare(g,grad[p].double()*coefficient,NORM_RTOL,"CLIP_ELEMENT"))
        first=matrix(m["exp_avg"],t0.shape).double()
        second=matrix(m["exp_avg_sq"],t0.shape).double()
        check(bool((second>=0).all()),"NEGATIVE_MOMENT")
        expected_m=.1*g
        expected_v=.001*g.square()
        errs["first"]=max(errs["first"],compare(first,expected_m,MOMENT_RTOL,"FIRST_MOMENT"))
        errs["second"]=max(errs["second"],compare(second,expected_v,MOMENT_RTOL,"SECOND_MOMENT"))
        update=lr*(expected_m/(1-.9))/((expected_v/(1-.999)).sqrt()+1e-8)
        err=(t1-(t0-update)).abs()
        check(bool((err<=8*FP_EPS*(t0.abs()+update.abs())+FP_FLOOR).all()),"ADAMW_UPDATE")
        errs["post"]=max(errs["post"],float(err.max()))
        delta.append(norm_sq(t1-t0))
    shifts=[]
    warm_b=[]
    a_change=[]
    b_change=[]
    for a,b in pairs:
        check(pre[a].shape[0]==pre[b].shape[1],"PAIR_SHAPE")
        warm_b.append(norm_sq(pre[b]))
        a_change.append(norm_sq(post[a].double()-pre[a].double()))
        b_change.append(norm_sq(post[b].double()-pre[b].double()))
        shifts.append(effective_sq(pre[a],pre[b],post[a],post[b],meta["scale"]))
    initial_b=total(warm_b)
    check(initial_b>0,"ZERO_WARM_START")
    shift=total(shifts)
    check(shift>0,"NO_EFFECTIVE_CHANGE")
    return dict(ok=True,verdict="SFT_FILL_NUMERICAL_CHECK_PASS",reviewer="E",
                offline_only=True,independent_h100_replay=False,teacher_effect_assessed=False,
                arm=arm,initial_b_norm=initial_b,a_shift=total(a_change),b_shift=total(b_change),
                optimizer_step=1,
                event_sha256=hashlib.sha256(canonical(event)).hexdigest(),
                step=1,sft=1024,teacher_tokens=0,candidate_weight=0,lr=lr,
                parameter_count=n,trainable_tensors=len(names),lora_pairs=len(pairs),
                before=before,after=after,adapter_matches=True,preclip=gnorm,postclip=cnorm,
                clip_factor=coefficient,parameter_shift=total(delta),effective_shift={"total":shift},
                max_abs_error=errs,arithmetic="CPU FP64 reference for FP32 inputs",
                counts_scope="event_metrics_consistency_only")


def verify(directory,held):
    root=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        with source(root,"meta.json",held) as f:
            meta=json.loads(f.read(),object_pairs_hook=unique)
        files=meta["files"]
        check(set(files)=={"weights.pt","adapter.safetensors"},"FILES")
        init()
        with torch.inference_mode():
            with source(root,"weights.pt",files["weights.pt"]) as f:
                weights=torch.load(f,map_location="cpu",weights_only=True)
            with source(root,"adapter.safetensors",files["adapter.safetensors"]) as f:
                export=load_safe(f.read())
            result=calculate(meta,weights,export)
        result.update(meta_sha256=held,files=files)
        return result
    finally:
        os.close(root)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--sha256",required=True)
    args=parser.parse_args()
    out,err=os.dup(1),os.dup(2)
    try:
        with open(os.devnull,"w") as sink:
            os.dup2(sink.fileno(),1)
            os.dup2(sink.fileno(),2)
        try:
            result=canonical(verify(args.directory,args.sha256))
            code=0
        except Exception as exc:
            reason=str(exc) if type(exc) is Reject else "INVALID_OR_UNAVAILABLE_EVIDENCE"
            result=canonical(dict(ok=False,reviewer="E",verdict="REJECT",reason=reason,
                                  teacher_effect_assessed=False,
                                  offline_only=True,independent_h100_replay=False))
            code=1
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(out,1)
        os.dup2(err,2)
        os.close(out)
        os.close(err)
    sys.stdout.buffer.write(result+b"\n")
    return code


if __name__=="__main__":
    sys.exit(main())
