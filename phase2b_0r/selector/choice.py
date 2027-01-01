"""v3.3. Ordered 8-row gate input, two strata, integer ranking. Standard library."""
from decimal import Decimal, localcontext, ROUND_HALF_UP
from hashlib import sha256
import re


def need(ok,reason):
    if not ok:
        raise ValueError(reason)


def sha(x):
    return type(x) is str and x!="0"*64 and re.fullmatch("[a-f0-9]{64}",x) is not None


def order(seed,step):
    """Two immutable global-index permutations shared by B, C, D and E."""
    need(type(seed) is int and seed >= 0 and type(step) is int and step >= 1,"seed or step")
    result = []
    for layer in range(2):
        pairs = []
        for j in range(4):
            tag = f"p2b0r-v1|{seed}|{step}|{layer}|{j}".encode("ascii")
            pairs.append((sha256(tag).digest(),4*layer+j))
        result.append([index for _,index in sorted(pairs)])
    return result


def _score(row):
    need(type(row) is dict and row.keys()=={"state","U","F","D","R","U_missing","D_missing"}
         and sha(row["state"]),"visit schema")
    u = row["U"]
    need(type(u) is str and re.fullmatch(r"[01](?:\.[0-9]{1,24})?",u)
         and Decimal(u)<=1,"U string")
    for name in "FDR":
        need(type(row[name]) is int and row[name] in (0,1),"F/D/R bit")
    for name,v in (("D",row["D"]),("U",Decimal(u))):
        flag = row[name+"_missing"]
        need(type(flag) is bool and (not flag or v==0),"missing value drift")
    # gate parses the decimal via float before using the shortest decimal
    # representation of that float. Keep integer F/D/R independent of arithmetic.
    fixed = 100_000_000*(3*row["F"]+2*row["D"]+row["R"])
    with localcontext() as ctx:
        ctx.prec = 50
        entropy = Decimal(str(float(u))) * 400_000_000
        return fixed + int(entropy.to_integral_value(rounding=ROUND_HALF_UP))


def select(seed,step,visits):
    """List position is the site identity, exactly as in gate.py."""
    need(type(visits) is list and len(visits)==8,"eight ordered visits")
    permutation = order(seed,step)
    scores = [_score(r) for r in visits]
    need(len({r["state"] for r in visits})==8,"duplicate state")
    critical,counts = [],[]
    for indices in permutation:
        first = max(indices,key=scores.__getitem__)
        critical.append(first)
        counts.append(sum(scores[i]==scores[first] for i in indices))
    return dict(random=[p[0] for p in permutation],critical=critical,
                top_count=counts,order=permutation,scores=scores)


def ordered(indexed):
    """Normalize out-of-order (global index, visit) pairs before stripping indices."""
    result = [None]*8
    for i,row in indexed:
        need(type(i) is int and 0<=i<8 and result[i] is None and type(row) is dict,
             "site index")
        result[i] = dict(row)
    need(None not in result,"incomplete visits")
    return result


def visit(*,state,public_check,source,artifact_source,dependency,artifact_dependency,
          raw,evidence_ref,finish_reason,parse,output_ids,entropy_ids,entropies,
          vocab_size,token_bytes,entropy_unit,entropy_source):
    """Ordinary public evidence and raw generation only. parse is a strict action parser."""
    import math
    need(sha(state) and public_check in ("PASS","FAIL","UNKNOWN") and
         type(vocab_size) is int and vocab_size>1 and callable(parse) and callable(token_bytes) and
         type(raw) is str and type(evidence_ref) is str and evidence_ref,"public inputs")
    meta = (source,artifact_source,dependency,artifact_dependency)
    missing = any(x in (None,"","UNKNOWN") for x in meta)
    mismatch = not missing and (source!=artifact_source or dependency!=artifact_dependency)
    result = dict(state=state,U="0",U_missing=True,D=int(mismatch),D_missing=missing,
                  F=int(public_check!="PASS"),R=0)
    if finish_reason!="stop":
        return result
    try:
        a = parse(raw)
        if (type(a) is not dict or a.get("evidence_ref")!=evidence_ref or
            a.get("action") not in ("HOLD","SUBMIT","EDIT","CHECK","REBUILD","DIAGNOSE")):
            return result
    except (ValueError,TypeError,RecursionError):
        return result
    result["R"]=int(a["action"] in ("SUBMIT","EDIT"))
    try:
        need(entropy_unit=="nats" and entropy_source=="raw_logits" and
             all(type(x) in (list,tuple) for x in (output_ids,entropy_ids,entropies)) and
             len(output_ids)==len(entropy_ids)==len(entropies)>0 and
             all(type(i) is int and 0<=i<vocab_size for i in (*output_ids,*entropy_ids)) and
             list(output_ids)==list(entropy_ids),"entropy alignment")
        body = raw.encode()
        spans = [(m.start()+1,m.end()-1)
                 for m in re.finditer(rb'"(?:[^"\\]|\\.)*"',body)
                 if body[:m.start()].rstrip().endswith(b":")]
        aligned=[]
        cursor=0
        for tok,h in zip(output_ids,entropies):
            chunk=token_bytes(tok)
            need(type(chunk) is bytes and chunk and body[cursor:cursor+len(chunk)]==chunk,"token bytes")
            end=cursor+len(chunk)
            if any(left<=cursor and end<=right for left,right in spans):
                aligned.append(h)
            cursor=end
        upper=math.log(vocab_size)
        need(cursor==len(body) and aligned and all(type(h) in (float,int) and math.isfinite(h)
             and 0<=h<=upper+1e-12 for h in aligned),"unavailable entropy")
        ratio=min(1.,math.fsum(aligned)/len(aligned)/upper)
        result.update(U=format(ratio,".24f").rstrip("0").rstrip(".") if ratio>0 else "0",
                      U_missing=False)
    except (KeyError,IndexError,TypeError,ValueError,OverflowError):
        pass
    return result


def decision(arm,seed,step,visits,*,s0,sampler,before=None):
    """Policy binding for C/D/E. M independently authenticates the committed head."""
    import json
    need(arm in ("C","D","E") and sha(s0) and sha(sampler) and type(step) is int,"correction arm")
    if arm=="C":
        need(sampler==s0,"C must sample from frozen S0")
    else:
        need(sampler==before and (step>1 or before==s0),"stale D/E sampler")
    result=select(seed,step,visits)
    bound=sha256(json.dumps(visits,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return dict(arm=arm,seed=seed,step=step,sampler=sampler,visits_sha256=bound,
                indices=list(result["critical" if arm=="E" else "random"]),**result)


def selected_state(locked,visits,layer,*,s0,before,selection_seq,last_commit_seq):
    """M calls on a trusted locked selection before resolving the two permitted states."""
    need(type(layer) is int and layer in (0,1) and type(selection_seq) is int and
         type(last_commit_seq) is int and 0<=last_commit_seq<selection_seq,"selection order")
    expected=decision(locked["arm"],locked["seed"],locked["step"],visits,s0=s0,
                      sampler=locked["sampler"],before=before)
    need(locked==expected,"selection drift")
    i=expected["indices"][layer]
    return i,visits[i]["state"]
