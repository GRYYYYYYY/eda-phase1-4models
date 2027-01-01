"""Five arm input validation and exact position replacement. No model or teacher I/O."""
from collections import defaultdict
from copy import deepcopy
from .alloc import allocate
from .targets import check, digest, label, need, sha


def assemble(arm,mode,step,spent,plan,bank,labels):
    """Consume preverified complete inputs. Each pair in plan uses absolute token coordinates."""
    need(arm in ("A","B","C","D","E") and mode in ("main","dose") and
         type(step) is int and 1<=step<=(32 if mode=="dose" else 128),"arm")
    need(type(spent) is int and (arm!="A" or spent==0) and
         len(labels)==(0 if arm=="A" else 2),"slots")
    ordered=[(i,j) for i,j in plan]
    need(len(ordered)==len(set(ordered))==1024,"SFT plan")
    anchors={i:bank[i] for i,j in ordered}
    for row in anchors.values():
        check(row)
    need(len({digest(x["ids"]) for x in anchors.values()})==len(anchors) and
         all(type(j) is int and j in anchors[i]["positions"] for i,j in ordered),"SFT targets")
    receipts={row["receipt_sha256"] for row in anchors.values()}
    need(len(receipts)==len(anchors),"anchor replay")
    ordinary_states={row["state_sha256"] for row in anchors.values()}
    lengths=[]
    for row in labels:
        if row["status"]=="ok":
            check(row)
            need(row["receipt_sha256"] not in receipts and row["state_sha256"] not in ordinary_states,
                 "replayed verifier or leaked reference")
            receipts.add(row["receipt_sha256"])
            lengths.append(len(row["positions"]))
        else:
            need(row["status"] in {"overflow","no_target","invalid","reference","unsafe","rejected",
                                  "failed_episode","skipped","failed_request"},"unrecognized refusal")
            lengths.append(0)
    chosen=allocate(mode,step,spent,lengths) if labels else []
    remaining=list(ordered)
    teachers=[]
    slots=[]
    for i,(row,offsets) in enumerate(zip(labels,chosen,strict=True)):
        start=896+64*i
        k=len(offsets)
        use=[row["positions"][q] for q in offsets]
        if k:
            teachers.append(dict(row,tag="T",source=i,use=use))
            remaining[start:start+k]=[None]*k
        slots.append(dict(slot=i,m=lengths[i],k=k,status=row["status"],offsets=offsets,
                          use=use,displaced=ordered[start:start+k],refill=ordered[start+k:start+64]))
    kept=defaultdict(list)
    for item in remaining:
        if item is not None:
            i,j=item
            kept[i].append(j)
    ordinary=[dict(anchors[i],tag="S",source=i,use=js) for i,js in kept.items()]
    sft=sum(len(x["use"]) for x in ordinary)
    k=sum(len(x["use"]) for x in teachers)
    need(sft+k==1024 and sft>=896,"denominator")
    return deepcopy(dict(arm=arm,mode=mode,step=step,spent=spent,slots=slots,
                         plan_sha256=digest(ordered),micro=ordinary+teachers,k=k,sft=sft))


def _scope(scope):
    group,arm,seed=scope["group"],scope["arm"],scope["seed"]
    n=scope["steps"]
    need(group in ("main","pilot","dose") and arm in ("A","B","C","D","E") and
         type(seed) is int and seed in ((17,29,43) if group=="main" else (17,)) and
         type(n) is int and n in {"main":(32,64,128),"pilot":(8,),"dose":(32,)}[group] and
         (seed==17 or n==128) and type(scope["batch"]) is str and scope["batch"] and
         sha(scope["protocol_sha256"]) and sha(scope["s0"]) and
         (scope["model"] is None if arm=="A" else sha(scope["model"])),"scope")
    return "dose" if group=="dose" else "main"


def cursor(scope,history):
    """Recompute the arm-local cursor exclusively from M-authenticated commits."""
    mode=_scope(scope)
    before=scope["s0"]
    receipts=set()
    last=spent=0
    bind=digest(scope)
    for n,e in enumerate(history,1):
        if scope["arm"] in ("B","C"):
            need(sha(e["offline_sha256"]) and e["offline_sha256"]==history[0]["offline_sha256"],
                 "preparation changed")
        else:
            need(e["offline_sha256"] is None,"unexpected preparation")
        need(n<=scope["steps"] and e["bind"]==bind and type(e["step"]) is int and e["step"]==n and
             e["before"]==before and sha(e["after"]) and e["after"]!=before and
             type(e["commit_seq"]) is int and e["commit_seq"]>last and e["spent"]==spent,"history")
        q=[] if scope["arm"]=="A" else allocate(mode,n,spent,e["lengths"])
        need(len(e["lengths"])==len(q)==(0 if scope["arm"]=="A" else 2) and
             e["k"]==sum(map(len,q)) and type(e["k"]) is int and e["sft"]==1024-e["k"] and
             len(e["receipts"])==len(q) and sha(e["batch_sha256"]),"history counts")
        for h in e["receipts"]:
            need(sha(h) and h not in receipts,"reused receipt")
            receipts.add(h)
        before,last,spent=e["after"],e["commit_seq"],spent+e["k"]
    return dict(step=len(history)+1,before=before,spent=spent,last=last,receipts=receipts)


def _packet(scope,n,p,sampler,last,seen,verify):
    arm=scope["arm"]
    need(p["bind"]==digest(scope) and type(p["step"]) is int and p["step"]==n and
         p["sampler"]==sampler and type(p["selection_seq"]) is int and p["selection_seq"]>last and
         len(p["indices"])==len(p["slots"])==2 and
         all(type(i) is int and 0<=i<8 for i in p["indices"]),"stale selection")
    if arm=="B":
        need(p["indices"]==[0,1] and p["visits"]==[],"B does not sample")
    else:
        states=[x["state"] for x in p["visits"]]
        need(len(states)==len(set(states))==8 and all(map(sha,states)) and
             [i//4 for i in p["indices"]]==[0,1],"strata")
    seq={p["selection_seq"]}
    for i,b in enumerate(p["slots"]):
        h=b["receipt_sha256"]
        slot_key=f'{scope["group"]}.{scope["seed"]}.{arm}.{n}.{i}'
        need(type(b["id"]) is int and b["slot"]==slot_key and
             b["id"]==p["indices"][i] and b["source"]=="deepseek_official_api" and
             type(b["teacher_seq"]) is int and b["teacher_seq"]>p["selection_seq"] and
             b["teacher_seq"] not in seq and sha(h) and h not in seen and
             all(type(b[k]) is bool for k in ("sent","unsafe","corrected")),"teacher receipt")
        seq.add(b["teacher_seq"])
        seen.add(h)
        target=b["target"]
        if target is not None:
            need(b["sent"] and target["result"]["unsafe"] is b["unsafe"],"teacher scope")
            if arm!="B":
                need(digest(target["visible"])==states[b["id"]],"shifted state")
        if arm=="B":
            need(not b["corrected"] and sha(b["episode"]) and type(b["turn"]) is int and
                 1<=b["turn"]<=4 and all(type(b[k]) is bool for k in ("terminal","success")),
                 "episode fields")
        else:
            need(all(b[k] is None for k in ("episode","turn","terminal","success")),"foreign trajectory")
    need(verify(scope,p) is True,"external binding")
    return max(seq)


def freeze(scope,packets,verify):
    """Seal a complete B or C preparation. M separately authenticates completion before training."""
    _scope(scope)
    arm=scope["arm"]
    need(arm in ("B","C") and len(packets)==scope["steps"],"incomplete preparation")
    seen,episodes=set(),set()
    current=[None,None]
    latest=0
    used_seq=set()
    for n,p in enumerate(packets,1):
        stop=_packet(scope,n,p,None if arm=="B" else scope["s0"],latest if arm=="B" else 0,seen,verify)
        seq={p["selection_seq"],*(b["teacher_seq"] for b in p["slots"])}
        need(not used_seq.intersection(seq),"reused preparation event")
        used_seq.update(seq)
        latest=max(latest,stop)
        if arm=="B":
            for i,b in enumerate(p["slots"]):
                episode=b["episode"]
                if current[i] is None:
                    need(episode not in episodes and b["turn"]==1,"trajectory restart")
                    episodes.add(episode)
                else:
                    need(current[i]==(episode,b["turn"],b["success"]),"trajectory continuity")
                need(b["terminal"] or b["turn"]<4,"unterminated episode")
                current[i]=None if b["terminal"] else (episode,b["turn"]+1,b["success"])
                if b["success"]:
                    need(b["target"] is not None and b["sent"] and not b["unsafe"],"failed trajectory")
                    r=b["target"]["result"]
                    need(r["valid"] is True and
                         ((r["submitted"] is True and r["action"]=="SUBMIT" and r["passed"] is True)
                          if b["terminal"] else (r["submitted"] is False and r["action"]!="SUBMIT")),
                         "trajectory outcome")
    need(current==[None,None],"truncated trajectory must be terminal")
    return dict(bind=digest(scope),last=latest,packets=deepcopy(packets))


def prepare(t,scope,history,plan,bank,*,packet=None,offline=None,seal=None,verify=None,limit=2048):
    """M pins the inputs. Only this arm's cumulative actual positions may affect its quota."""
    cur=cursor(scope,history)
    arm=scope["arm"]
    n=cur["step"]
    need(n<=scope["steps"],"finished")
    if arm=="A":
        need(packet is offline is seal is verify is None,"teacher exposure to A")
        slots=[]
        last=cur["last"]
        receipt=None
    else:
        if arm in ("B","C"):
            need(packet is None and verify is None and sha(seal) and digest(offline)==seal and
                 offline["bind"]==digest(scope) and len(offline["packets"])==scope["steps"] and
                 (not history or (offline["last"]<history[0]["commit_seq"] and
                  seal==history[0]["offline_sha256"])),"frozen input")
            packet=offline["packets"][n-1]
            last=max(cur["last"],offline["last"])
        else:
            need(offline is seal is None and packet is not None,"online input")
            last=_packet(scope,n,packet,cur["before"],cur["last"],cur["receipts"],verify)
        slots=packet["slots"]
        receipt=digest(packet)
    labels=[]
    for b in slots:
        if arm=="B" and not b["success"]:
            row=dict(status="failed_episode")
        elif b["target"] is None:
            row=dict(status="failed_request" if b["sent"] else "skipped")
        else:
            row=label(t,b["target"],limit)
        if b["corrected"]:
            need(row["status"]=="ok" and b["target"]["result"]["passed"] is True and
                 b["target"]["result"]["action"] not in ("CHECK","DIAGNOSE"),"false correction")
        labels.append(row)
    x=assemble(arm,_scope(scope),n,cur["spent"],plan,bank,labels)
    x.update(bind=digest(scope),before=cur["before"],after_seq=last,packet_sha256=receipt,
             offline_sha256=seal,
             receipts=[b["receipt_sha256"] for b in slots])
    for s,b in zip(x["slots"],slots,strict=True):
        s.update(id=b["id"],ledger_slot=b["slot"],accepted=s["m"]>0,corrected=b["corrected"],
                 sent=b["sent"],unsafe=b["unsafe"],teacher_seq=b["teacher_seq"],
                 receipt_sha256=b["receipt_sha256"])
    return x


def commit_record(batch,batch_sha256,after,commit_seq):
    """Return metadata only. The owner must commit this WITH the durable optimizer state."""
    need(digest(batch)==batch_sha256 and sha(after) and after!=batch["before"] and
         type(commit_seq) is int and commit_seq>batch["after_seq"],"commit")
    return dict(bind=batch["bind"],step=batch["step"],spent=batch["spent"],before=batch["before"],
                after=after,commit_seq=commit_seq,k=batch["k"],sft=batch["sft"],
                lengths=[x["m"] for x in batch["slots"]],receipts=batch["receipts"],
                batch_sha256=batch_sha256,offline_sha256=batch["offline_sha256"])
