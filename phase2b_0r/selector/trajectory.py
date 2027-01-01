"""Offline selector for v3.3 B. No student, no teacher calls and no filesystem discovery."""
from copy import deepcopy
import hashlib
import json
import re

from .choice import need, order, sha


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def fields(obj,names):
    need(type(obj) is dict and obj.keys()==set(names.split()),"wrong fields")


def freeze(scope,course):
    """The queue is fixed by the initial curriculum, never by a student or trajectory."""
    fields(scope,"batch group seed s0 model protocol_sha256")
    seed,g = scope["seed"],scope["group"]
    need(type(course) is list and g in ("pilot","main","dose")
         and len(course) in {"pilot":(8,),"main":(32,64,128),"dose":(32,)}[g]
         and type(scope["batch"]) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,100}",scope["batch"])
         and type(seed) is int and seed in ((17,29,43) if g=="main" else (17,))
         and all(sha(scope[k]) for k in ("s0","model","protocol_sha256")),"B scope")
    queues = [[],[]]
    ids,states = set(),set()
    for t,row in enumerate(course,1):
        fields(row,"curriculum_sha256 starts")
        starts = row["starts"]
        need(sha(row["curriculum_sha256"]) and type(starts) is list and len(starts)==8,"lesson")
        for i,r in enumerate(starts):
            fields(r,"id kind state")
            need(type(r["id"]) is str and r["id"] and sha(r["state"]) and
                 r["kind"] in ("edit","hold","rebuild") and (r["kind"]=="edit")== (i>=4),
                 "stratum or start")
        need(len({r["id"] for r in starts})==len({r["state"] for r in starts})==8,"start collision")
        for layer,p in enumerate(order(seed,t)):
            r = starts[p[0]]
            need(r["id"] not in ids and r["state"] not in states,"repeated B start")
            ids.add(r["id"])
            states.add(r["state"])
            queues[layer].append(dict(source_step=t,index=p[0],start_sha256=digest(r),
                                      state=r["state"]))
    return deepcopy(dict(scope=scope,course=course,queues=queues))


def allocate(group,step,spent,lengths):
    """Original value offsets, including zero allocation after exhausting the dose."""
    lim = {"main":128,"pilot":8,"dose":32}
    need(group in lim and type(step) is int and 1 <= step <= lim[group] and
         type(spent) is int and 0<=spent<=(8*min(step-1,24) if group=="dose" else 128*(step-1))
         and type(lengths) in (tuple,list) and len(lengths)==2
         and all(type(m) is int and 0<=m<=512 for m in lengths),"allocation")
    k = [min(64,m) for m in lengths]
    if group=="dose" and sum(k):
        total = sum(k)
        available = min(total,8*min(step,24)-spent)
        a,left = divmod(available*k[0],total)
        first = a+int(2*left>=total)
        k = [first,available-first]
    return [[(2*j+1)*m//(2*n) for j in range(n)] for m,n in zip(lengths,k)]


_FLAGS = dict(EDIT="applies legal_change compile_ok simulation_ok synthesis_ok target_ok regression_ok",
    REBUILD="stale_reproduced ran_clean problem_resolved rtl_unchanged",
    HOLD="artifact_current clean_recheck_ok rebuild_obligation_met",
    SUBMIT="artifact_current clean_recheck_ok rebuild_obligation_met",
    CHECK="tool_allowed ran_tool new_info_verified",DIAGNOSE="tool_allowed ran_tool new_info_verified")
_COMMON = "valid verified safe receipt_ok state_match evidence_match replayable"


def _action(r,state):
    fields(r,"state action action_sha256 after executed submitted target regression verdict positions encoding_sha256")
    name,v,positions = r["action"],r["verdict"],r["positions"]
    need(type(name) is str and name in _FLAGS and type(v) is dict and v["action"]==name and
         r["state"]==state and sha(r["action_sha256"]) and sha(r["after"]) and
         all(type(r[k]) is bool for k in ("executed","submitted")) and
         all(type(v[k]) is bool for k in ("unsafe","valid","passed")) and
         (not r["submitted"] or name=="SUBMIT"),"action binding")
    need(type(positions) is list and len(positions)<=512 and
         all(type(p) is int and p>0 for p in positions) and positions==sorted(set(positions))
         and (sha(r["encoding_sha256"]) if positions else r["encoding_sha256"] is None),"target positions")
    legal = r["executed"] and v["valid"] and not v["unsafe"]
    good = (legal and all(v.get(k) is True for k in (_COMMON+" "+_FLAGS[name]).split())
            and (v["passed"] or name in ("CHECK","DIAGNOSE")))
    win = (good and name=="SUBMIT" and r["submitted"] and
           r["target"]=="PASS" and r["regression"]=="PASS")
    return legal,good,win


class Queue:
    """Serialized M-owned event stream. Every event must be durable before advancing."""
    def __init__(self,frozen,*,expected_sha256,persist,verify_receipt):
        fields(frozen,"scope course queues")
        need(digest(frozen)==expected_sha256==digest(freeze(frozen["scope"],frozen["course"]))
             and callable(persist) and callable(verify_receipt),"unverified queue")
        self._f = deepcopy(frozen)
        self._initial = self._head = expected_sha256
        self._persist,self._verify = persist,verify_receipt
        self._next = 1
        self._cursor = [0,0]
        self._active = [None,None]
        self._remaining = [None,None]
        self._receipts = set()
        self._rows = []
        self._wins = {}
        self._seq = 0
        self._selection = self._sealed = None
        self._broken = False

    @property
    def head(self):
        return self._head

    @property
    def _total(self):
        return len(self._f["course"])

    def _ready(self):
        need(not self._broken and self._sealed is None,"sealed or interrupted queue")

    def _record(self,kind,seq,body):
        self._ready()
        need(type(seq) is int and seq>self._seq,"sequence reversal")
        entry = dict(kind=kind,seq=seq,prev=self._head,body=deepcopy(body))
        h = digest(entry)
        self._broken = True
        need(self._persist(entry)==h and digest(entry)==h,"log not confirmed")
        self._seq,self._head = seq,h
        self._broken = False

    def _new(self,layer):
        start = self._f["queues"][layer][self._cursor[layer]]
        ep = digest(["v33.B",self._initial,layer,start])
        return dict(**start,episode=ep,turn=1,history_sha256=digest([]))

    def choice(self):
        self._ready()
        need(self._selection is None and self._next<=self._total,"two closed slots required")
        slots = [self._active[l] or self._new(l) for l in (0,1)]
        return deepcopy(dict(frozen_sha256=self._initial,step=self._next,indices=[0,1],
             curriculum_sha256=self._f["course"][self._next-1]["curriculum_sha256"],slots=slots))

    def open(self,seq,choice_sha256):
        row = self.choice()
        need(digest(row)==choice_sha256,"stale choice")
        self._record("selection",seq,row)
        for layer in (0,1):
            if self._active[layer] is None:
                self._cursor[layer]+=1
        self._selection = dict(seq=seq,row=row)
        self._remaining = ["new","new"]

    def begin(self,layer,seq):
        self._ready()
        need(self._selection is not None and type(layer) is int and layer in (0,1) and
             self._remaining[layer]=="new","no dispatch or already requested")
        s = self._f["scope"]
        info = self._selection["row"]["slots"][layer]
        # Only material resolved from the state and own-history hashes is model input.
        request = dict(batch=s["batch"],protocol_sha256=s["protocol_sha256"],model=s["model"],
            slot=f'{s["group"]}.{s["seed"]}.B.{self._next}.{layer}',layer=layer,
            selection_seq=self._selection["seq"],intent_seq=seq,
            **{k:info[k] for k in ("episode","turn","state","history_sha256")})
        self._record("intent",seq,request)
        self._remaining[layer] = dict(request=request)
        return deepcopy(request)

    def pending(self):
        """Only for host lookup. No new dispatch or permission."""
        return {i:digest(x["request"]) for i,x in enumerate(self._remaining)
                if type(x) is dict and "request" in x}

    def cursor(self):
        """The host may continue untouched slots only. Pending entries require lookup."""
        need(not self._broken,"reload protected log")
        return dict(step=self._next if self._next<=self._total else None,
            sealed=self._sealed,head=self._head,last_seq=self._seq,
            selection_seq=self._selection["seq"] if self._selection else None,
            ready=[i for i,x in enumerate(self._remaining) if x=="new"],pending=self.pending())

    def append(self,layer,receipt):
        self._ready()
        need(type(layer) is int and layer in (0,1) and type(self._remaining[layer]) is dict and
             "request" in self._remaining[layer],"no pending request")
        req = self._remaining[layer]["request"]
        x = deepcopy(receipt)
        fields(x,"teacher_seq request_sha256 receipt_sha256 sent unsafe status result")
        status,h = x["status"],x["receipt_sha256"]
        need(x["request_sha256"]==digest(req) and sha(h) and h not in self._receipts and
             type(x["sent"]) is type(x["unsafe"]) is bool and
             status in ("action","invalid","timeout","refusal","length","error","skipped") and
             x["sent"] is (status!="skipped") and (x["sent"] or not x["unsafe"]) and
             self._verify(deepcopy(req),deepcopy(x)) is True,"unbound teacher event")
        r = x["result"]
        if status=="action":
            legal,good,win = _action(r,req["state"])
            need(x["unsafe"] is r["verdict"]["unsafe"],"safety mismatch")
        else:
            need(r is None,"failed response cannot yield label")
            legal=good=win=False
        terminal = (not legal or r["action"]=="SUBMIT" or req["turn"]==4 or self._next==self._total)
        self._record("receipt",x["teacher_seq"],dict(layer=layer,receipt=x))
        self._receipts.add(h)
        item = self._selection["row"]["slots"][layer]
        if terminal:
            self._wins[req["episode"]]=win
            self._active[layer]=None
        else:
            history = digest([req["history_sha256"],req["state"],r["action_sha256"],r["after"]])
            self._active[layer]=dict(item,state=r["after"],turn=req["turn"]+1,history_sha256=history)
        self._remaining[layer]=dict(req=req,receipt=x,terminal=terminal,good=good)
        if all(type(a) is dict and "receipt" in a for a in self._remaining):
            self._rows.append(dict(choice=self._selection,items=self._remaining))
            self._remaining=[None,None]
            self._selection=None
            self._next+=1

    def seal(self,seq):
        self._ready()
        need(self._next==self._total+1 and self._selection is None and not any(self._active)
             and len(self._wins)==sum(self._cursor) and len(self._receipts)==2*self._total,
             "unclosed demonstrations")
        self._record("seal",seq,dict(outcomes=self._wins,rows_sha256=digest(self._rows)))
        self._sealed=self._head
        return self._sealed

    @classmethod
    def restore(cls,frozen,*,expected_sha256,log,expected_head,persist,verify_receipt):
        """Replay only immutable records. Never invoke the real persister on replay."""
        need(callable(persist) and type(log) is list,"log")
        records=iter(deepcopy(log))
        def replay(actual):
            need(canonical(actual)==canonical(entry),"event replay mismatch")
            return digest(actual)
        q=cls(frozen,expected_sha256=expected_sha256,persist=replay,verify_receipt=verify_receipt)
        for entry in records:
            op,seq,b=entry["kind"],entry["seq"],entry["body"]
            if op=="selection":
                q.open(seq,digest(b))
            elif op=="intent":
                q.begin(b["layer"],seq)
            elif op=="receipt":
                q.append(b["layer"],b["receipt"])
            elif op=="seal":
                q.seal(seq)
            else:
                raise ValueError("unknown B event")
        need(q.head==expected_head,"head drift")
        q._persist=persist
        return q

    def eligible_positions(self,step):
        """Full ordered positions for TRAIN to independently compare with verified masks."""
        need(self._sealed is not None and self._sealed==self._head and type(step) is int
             and 1<=step<=self._total,"seal or step")
        return [list(item["receipt"]["result"]["positions"])
                if self._wins[item["req"]["episode"]] and item["good"] else []
                for item in self._rows[step-1]["items"]]

    def _packet(self,step,spent):
        row = self._rows[step-1]
        group = self._f["scope"]["group"]
        blocks,targets,eligible_positions = [],[],self.eligible_positions(step)
        for layer,item in enumerate(row["items"]):
            req,x = item["req"],item["receipt"]
            win = self._wins[req["episode"]]
            positions = eligible_positions[layer]
            blocks.append(dict(id=layer,slot=req["slot"],teacher_seq=x["teacher_seq"],
                source="deepseek_official_api",receipt_sha256=x["receipt_sha256"],m=len(positions),
                accepted=bool(positions),corrected=False,unsafe=x["unsafe"],sent=x["sent"],
                episode=req["episode"],turn=req["turn"],terminal=item["terminal"],success=win))
        lengths=[b["m"] for b in blocks]
        offsets=allocate(group,step,spent,lengths)
        sft=list(range(896))
        for layer,picked in enumerate(offsets):
            k=len(picked)
            blocks[layer]["k"]=k
            sft.extend(range(896+64*layer+k,960+64*layer))
            if not k:
                targets.append(None)
                continue
            item=row["items"][layer]
            req,r = item["req"],item["receipt"]["result"]
            targets.append(dict(state=req["state"],history_sha256=req["history_sha256"],
                action_sha256=r["action_sha256"],encoding_sha256=r["encoding_sha256"],
                positions=[eligible_positions[layer][j] for j in picked]))
        choice=row["choice"]
        gate=dict(batch=self._f["scope"]["batch"],group=group,seed=self._f["scope"]["seed"],
            arm="B",step=step,model=self._f["scope"]["model"],sampler=None,
            visits=[],indices=[0,1],selection_seq=choice["seq"],blocks=blocks,sft=len(sft),
            curriculum_sha256=choice["row"]["curriculum_sha256"])
        return dict(gate=gate,targets=targets,sft_offsets=sft)

    def packet(self,step,spent):
        """Immutable row projection. M and TRAIN bind spent and step to the last commit."""
        need(self._sealed is not None and self._sealed==self._head and
             type(step) is int and 1<=step<=self._total and type(spent) is int,"seal required")
        expected=0
        for t in range(1,step):
            expected+=1024-self._packet(t,expected)["gate"]["sft"]
        need(spent==expected,"drift in prior committed dose")
        return self._packet(step,spent)

    def summary(self):
        need(self._sealed is not None,"seal required")
        report=[dict(starts=n,success=0,sent=0,usable=0,planned_k=0) for n in self._cursor]
        spent=0
        for t in range(1,self._total+1):
            p=self._packet(t,spent)
            for b in p["gate"]["blocks"]:
                stats=report[b["id"]]
                stats["success"]+=int(b["success"] and b["terminal"])
                stats["sent"]+=int(b["sent"])
                stats["usable"]+=int(b["accepted"])
                stats["planned_k"]+=b["k"]
                spent+=b["k"]
        return report
