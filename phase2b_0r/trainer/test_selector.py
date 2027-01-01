"""Offline integration against SEL's actual Queue. All rows are synthetic."""
import unittest
from copy import deepcopy
from selector import trajectory
from .alloc import check_packet
from .targets import digest


def case(group,total):
    ctx=dict(batch="synthetic",group=group,seed=17,s0=digest(1),model=digest(2),protocol_sha256=digest(3))
    course=[dict(curriculum_sha256=digest(t),
                 starts=[dict(id=f"{t}_{i}",kind="edit" if i>3 else "hold",state=digest([t,i]))
                         for i in range(8)]) for t in range(total)]
    f=trajectory.freeze(ctx,course)
    q=trajectory.Queue(f,expected_sha256=digest(f),persist=digest,verify_receipt=lambda *_:True)
    rows=[]
    for t in range(1,total+1):
        q.open(10*t,digest(q.choice()))
        positions=[]
        for i in range(2):
            req=q.begin(i,10*t+1+i*2)
            seq=10*t+2+i*2
            pos=list(range(2,145 if i else 14))
            # Failed two-turn demonstration on the second layer.
            name="HOLD" if t==1 and i else "SUBMIT"
            good=not (i and t in (1,2))
            flags="valid verified safe receipt_ok state_match evidence_match replayable "
            flags+="artifact_current clean_recheck_ok rebuild_obligation_met"
            verdict=dict(dict.fromkeys(flags.split(),True),unsafe=False,passed=True,action=name)
            result=dict(state=req["state"],action=name,action_sha256=digest([seq,"act"]),
                        after=digest([seq,"next"]),executed=True,submitted=name=="SUBMIT",
                        target="PASS",regression="PASS",verdict=verdict,positions=pos,
                        encoding_sha256=digest([seq,"enc"]))
            failed=bool(i and t==2)
            q.append(i,dict(teacher_seq=seq,request_sha256=digest(req),receipt_sha256=digest([seq,"rec"]),
                            sent=True,unsafe=False,status="invalid" if failed else "action",
                            result=None if failed else result))
            positions.append(pos if good else [])
        rows.append(positions)
    q.seal(10*total+10)
    return q,rows


class Selector(unittest.TestCase):
    def test_actual_queue(self):
        for group,total in (("pilot",8),("main",32),("dose",32)):
            q,rows=case(group,total)
            spent=0
            for t,pos in enumerate(rows,1):
                packet=q.packet(t,spent)
                self.assertEqual(pos,q.eligible_positions(t))
                x=check_packet(packet,spent,q.eligible_positions(t))
                self.assertEqual(len(x["sft_offsets"])+sum(x["k"]),1024)
                if t<=2:
                    self.assertEqual(x["m"][1],0)
                if group=="dose" and t>=25:
                    self.assertEqual(x["k"],[0,0])
                    self.assertTrue(all(b["accepted"] for b in packet["gate"]["blocks"]))
                spent+=sum(x["k"])
            if group=="dose":
                self.assertEqual(spent,192)

    def test_broken_slot_or_physical_mask(self):
        q,rows=case("pilot",8)
        p=q.packet(1,0)
        for change in ("slot","first","keep","arm"):
            bad=deepcopy(p)
            if change=="slot":
                bad["gate"]["blocks"][0]["slot"]=0
            if change=="first":
                bad["targets"][0]["positions"][0]+=1
            if change=="keep":
                bad["sft_offsets"][0]=1
            if change=="arm":
                bad["gate"]["blocks"][1]["slot"]="pilot.17.C.1.1"
            self.assertRaises(ValueError,check_packet,bad,0,rows[0])
