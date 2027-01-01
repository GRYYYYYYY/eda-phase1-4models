"""Check the consistency of a synthetic or exported four-arm step matrix."""
import json
import math
import re

ARMS = {'W2+': 0, 'W3': 8, 'W4-R': 2, 'W4-K': 2}
PRO, FLASH = "deepseek-v4-pro", "deepseek-flash"


def require(x, msg):
    if not x:
        raise ValueError(msg)


def digest(value):
    return isinstance(value,str) and re.fullmatch("[a-f0-9]{64}",value)

def validate(r,teacher=PRO):
    a=r["arm"]
    require(a in ARMS, "unknown main arm")
    n=ARMS[a]
    require(teacher in (PRO,FLASH),"invalid locked teacher")
    require(r.get("teacher")== (teacher if n else None),"wrong teacher")
    ids=r["selected"]
    require(isinstance(ids,list) and all(type(i) is int and 0<=i<8 for i in ids),"block ID")
    require(len(ids)==len(set(ids))==n,"wrong selection count or repeated block")
    require(r["sites"]==(8 if n else 0), "site count")
    require(all(digest(r[k]) for k in ("policy_before","policy_after","lock_sha256")), "hash format")
    if n==2:
        require(sum(i<4 for i in ids)==1,"strata mismatch")
    if n:
        v=r["scores"]
        require(isinstance(v,list) and len(v)==8 and all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in v), "scores")
    else:
        require(r.get("scores",[])==[], "SFT scores must be empty")
    if a=="W4-K":
        top={max(range(j,j+4),key=lambda i:v[i]) for j in (0,4)}
        require(set(ids)==top,"selector mismatch")
    require(type(r["selection_seq"]) is int and r["selection_seq"]>=0,"selection sequence")
    blocks=r["blocks"]
    require(isinstance(blocks,list) and len(blocks)==n,"block records")
    require(all(type(b["id"]) is int for b in blocks) and {b["id"] for b in blocks}==set(ids),"block mismatch")
    seqs=set()
    for b in blocks:
        t=b["targets"]
        require(type(t) is int and 0<=t<=64, "invalid teacher targets")
        require(type(b["accepted"]) is bool and (not t or b["accepted"]), "unverified training")
        seq=b["send_seq"]
        if seq is None:
            require(t==0 and not b["accepted"] and b.get("reason"), "unexplained unsent block")
        else:
            require(type(seq) is int and seq>r["selection_seq"], "query before selection")
            require(seq not in seqs,"duplicate send event")
            seqs.add(seq)
    k=sum(b["targets"] for b in blocks)
    require(type(r["sft"]) is int and r["sft"]+k==1024, "target total")
    return n,k,sum(b["send_seq"] is not None for b in blocks)

def audit(path,lock,seeds,steps,teacher=PRO):
    require(digest(lock),"provide independently frozen SHA-256")
    require(seeds in ([17],[17,29,43]),"seed set")
    require(steps in (32,64,128) and (steps==128 or seeds==[17]),"step plan")
    counters={}
    last={}
    initial=set()
    sent_events=set()
    nt=slot=target=sent=0
    with open(path,encoding="utf-8") as f:
        for line_no,line in enumerate(f,1):
            try:
                r=json.loads(line)
                require(r["lock_sha256"]==lock,"wrong lock")
                a=r["arm"]
                seed=r["seed"]
                require(type(seed) is int and seed in seeds,"seed")
                key=(seed,a)
                i=counters.get(key,0)+1
                require(type(r["step"]) is int and r["step"]==i and i<=steps,"step order")
                n,k,p=validate(r,teacher)
                for b in r["blocks"]:
                    ev=b["send_seq"]
                    if ev is not None:
                        require(ev not in sent_events,"outbound attempt reused across updates")
                        sent_events.add(ev)
                if i==1:
                    initial.add(r["policy_before"])
                else:
                    require(r["policy_before"]==last[key],"stale policy")
                counters[key]=i
                last[key]=r["policy_after"]
                nt+=1
                slot+=n
                target+=k
                sent+=p
            except Exception as e:
                raise ValueError(f"line {line_no}: {e}") from e
    require(len(initial)==1,"different S0")
    require(counters=={(s,a):steps for s in seeds for a in ARMS},"incomplete matrix")
    print("STRUCTURE ONLY",{"steps":nt,"targets":nt*1024,"selected":slot,"teacher_targets":target,
                             "blocks_sent":sent,"unsent":slot-sent})
    if sent!=slot or not target:
        print("WARNING: missing sends or zero effective supervision. Inspect raw evidence.")
    return nt,slot,target,sent
