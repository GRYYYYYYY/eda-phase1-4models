"""Synthetic gates. No data source, actual calibration or transport."""
from copy import deepcopy
import unittest
from .choice import order
from trainer.alloc import check_packet
from .trajectory import Queue,allocate,digest,freeze
import offline_reference as dose
from offline_reference import check_trajectory_order


FLAGS=dict(CHECK="tool_allowed ran_tool new_info_verified",SUBMIT="artifact_current clean_recheck_ok rebuild_obligation_met",
           HOLD="artifact_current clean_recheck_ok rebuild_obligation_met",
           EDIT="applies legal_change compile_ok simulation_ok synthesis_ok target_ok regression_ok")


def table(group="pilot",scope=None,curr=None):
    s=scope or dict(batch="synthetic",seed=17,group=group,model=digest("teacher"),
                   protocol_sha256=digest("p"),s0=digest("s0"))
    n=8 if group=="pilot" else 32
    return freeze(s,[dict(curriculum_sha256=curr[t] if curr else digest(["lesson",t]),
        starts=[dict(id=f"job{t}.{i}",kind="edit" if i>=4 else "hold",state=digest(["v",t,i]))
                for i in range(8)]) for t in range(n)])


def verified(req,x):
    return x["receipt_sha256"]==digest([req,{k:v for k,v in x.items() if k!="receipt_sha256"}])


def response(req,seq,verb="SUBMIT",*,m=66,bad=False,unsafe=False,passed=None,info=True):
    action=verb in FLAGS
    out=dict(teacher_seq=seq,request_sha256=digest(req),sent=verb!="skipped",
             unsafe=unsafe,status="action" if action else verb,result=None)
    if action:
        keys="valid verified safe receipt_ok state_match evidence_match replayable "+FLAGS[verb]
        v=dict(action=verb,unsafe=unsafe,passed=verb!="CHECK" if passed is None else passed,
               **dict.fromkeys(keys.split(),True))
        if verb=="CHECK":
            v["new_info_verified"]=info
        out["result"]=dict(state=req["state"],after=digest(["post",seq]),action=verb,
            action_sha256=digest([verb,seq]),executed=True,submitted=verb=="SUBMIT",
            target="FAIL" if bad else "PASS",regression="PASS",verdict=v,
            positions=list(range(20,20+m)),encoding_sha256=digest(["enc",seq]) if m else None)
    out["receipt_sha256"]=digest([req,out])
    return out


class Fixture:
    def __init__(self,f):
        self.f=f
        self.events=[]
        self.q=Queue(f,expected_sha256=digest(f),persist=self.store,verify_receipt=verified)
    def store(self,event):
        self.events.append(deepcopy(event))
        return digest(event)
    def restore(self,events=None):
        return Queue.restore(self.f,expected_sha256=digest(self.f),
            log=self.events if events is None else events,expected_head=self.q.head,
            persist=self.store,verify_receipt=verified)
    def row(self,t,pair,base=0):
        seq=base+t*10
        a=self.q.choice()
        self.q.open(seq,digest(a))
        requests=[self.q.begin(i,seq+i+1) for i in (0,1)]
        for i in (1,0):
            self.q.append(i,response(requests[i],seq+4-i,**pair[i]))
        return requests


class Episodes(unittest.TestCase):
    def test_fixed_queue_cross_step_and_refills(self):
        f=table()
        h=Fixture(f)
        q=h.q
        schedule=[
            [dict(verb="CHECK",m=12),dict(verb="HOLD")],
            [{},dict(bad=True)],
            [dict(verb="EDIT"),{}],
            [dict(verb="timeout"),dict(verb="skipped")],
            [dict(verb="HOLD"),dict(verb="EDIT",unsafe=True)],
            [dict(verb="HOLD"),{}],
            [dict(verb="HOLD"),dict(verb="HOLD")],
            [dict(verb="HOLD"),dict(verb="HOLD")]]
        requests=[]
        for t,pair in enumerate(schedule,1):
            requests.append(h.row(t,pair))
            with self.assertRaises(ValueError):
                q.packet(1,0)
        q.seal(90)
        self.assertEqual(requests[1][0]["state"],digest(["post",14]))
        self.assertEqual(requests[2][0]["state"],f["course"][1]["starts"][order(17,2)[0][0]]["state"])
        self.assertEqual(requests[1][0]["episode"],requests[0][0]["episode"])
        self.assertNotIn("success",requests[1][0])
        self.assertNotIn("attempt",requests[1][0])
        packets=[]
        spent=0
        for t in range(1,9):
            p=q.packet(t,spent)
            check_packet(p,spent,q.eligible_positions(t))
            self.assertEqual(p["gate"]["sft"],len(p["sft_offsets"]))
            spent+=sum(b["k"] for b in p["gate"]["blocks"])
            self.assertEqual(len(p["sft_offsets"])+sum(b["k"] for b in p["gate"]["blocks"]),1024)
            packets.append(p)
        self.assertEqual(packets[0]["targets"][0]["state"],requests[0][0]["state"])
        self.assertEqual(packets[0]["sft_offsets"],list(range(896))+list(range(908,1024)))
        self.assertEqual(packets[0]["gate"]["sft"],1012)
        self.assertIsNone(packets[0]["targets"][1])
        self.assertEqual([p["gate"]["blocks"][0]["k"] for p in packets],[12,64,0,0,0,0,0,0])
        self.assertEqual([p["gate"]["blocks"][1]["k"] for p in packets],[0,0,64,0,0,64,0,0])
        self.assertEqual(packets[7]["gate"]["blocks"][0]["turn"],4)
        self.assertTrue(all(b["terminal"] for b in packets[7]["gate"]["blocks"]))
        self.assertEqual([r["starts"] for r in q.summary()],[3,6])
        self.assertEqual([r["success"] for r in q.summary()],[1,2])
        self.assertEqual(h.restore().summary(),q.summary())
        with self.assertRaises(ValueError):
            q.packet(2,0)

    def test_pair_barrier_and_interruption(self):
        h=Fixture(table())
        q=h.q
        q.open(4,digest(q.choice()))
        x=q.begin(0,5)
        q=h.restore()
        self.assertEqual(q.pending(),{0:digest(x)})
        self.assertEqual(q.cursor()["ready"],[1])
        with self.assertRaises(ValueError):
            q.begin(0,6)
        r=response(x,6)
        with self.assertRaises(ValueError):
            q.append(0,dict(r,receipt_sha256=digest("other")))
        q.append(0,r)
        with self.assertRaises(ValueError):
            q.choice()
        with self.assertRaises(ValueError):
            q.seal(7)
        y=q.begin(1,7)
        with self.assertRaises(ValueError):
            q.append(1,r)
        q.append(1,response(y,8,"skipped"))
        with self.assertRaises(ValueError):
            q.open(8,digest(q.choice()))
        q.open(9,digest(q.choice()))
        h.q=q
        self.assertEqual(h.restore().head,q.head)
        entries=deepcopy(h.events)
        entries[1]["body"]["state"]=digest("swapped")
        with self.assertRaises(ValueError):
            h.restore(entries)
        with self.assertRaises(ValueError):
            h.restore(h.events[:-1])

    def test_persistence_failure_and_wrong_schedule(self):
        f=table()
        q=Queue(f,expected_sha256=digest(f),persist=lambda x:None,verify_receipt=verified)
        with self.assertRaises(ValueError):
            q.open(1,digest(q.choice()))
        with self.assertRaises(ValueError):
            q.choice()
        f["queues"][0][0]["index"]=3
        with self.assertRaises(ValueError):
            Queue(f,expected_sha256=digest(f),persist=digest,verify_receipt=verified)
        c=deepcopy(f["course"])
        c[1]["starts"][order(17,2)[0][0]]=c[0]["starts"][order(17,1)[0][0]]
        with self.assertRaises(ValueError):
            freeze(f["scope"],c)

    def test_whole_failure_vs_individual_qualification(self):
        h=Fixture(table())
        h.row(1,[dict(verb="CHECK",info=False),dict(verb="CHECK")])
        h.row(2,[{},dict(verb="SUBMIT",passed=False)])
        h.row(3,[dict(verb="SUBMIT",unsafe=True),dict(verb="invalid")])
        for t in range(4,9):
            h.row(t,[dict(verb="refusal"),dict(verb="length")])
        h.q.seal(85)
        blocks=h.q.packet(1,0)["gate"]["blocks"]
        self.assertEqual([(b["success"],b["accepted"]) for b in blocks],[(True,False),(False,False)])
        self.assertEqual(h.q.packet(2,0)["gate"]["sft"],960)
        self.assertEqual(h.q.packet(3,64)["gate"]["sft"],1024)

    def test_dose_exhaustion_and_no_double_sampling(self):
        h=Fixture(table("dose"))
        for t in range(1,33):
            h.row(t,[dict(m=142),dict(m=12)])
        h.q.seal(400)
        spent=0
        for t in range(1,33):
            p=h.q.packet(t,spent)
            check_packet(p,spent,h.q.eligible_positions(t))
            idx=dose.allocate("dose",t,spent,[142,12])
            for i,target in enumerate(p["targets"]):
                self.assertEqual([] if not target else target["positions"],[j+20 for j in idx[i]])
            if t>24:
                self.assertTrue(all(b["accepted"] and b["k"]==0 for b in p["gate"]["blocks"]))
                self.assertEqual(p["targets"],[None,None])
            spent+=1024-p["gate"]["sft"]
        self.assertEqual(spent,192)
        for step in (1,2,24,25,32):
            for prior in (0,8*min(step-1,24)):
                for a in (0,1,4,12,64,65,142,512):
                    for b in (0,1,7,32,64,250):
                        self.assertEqual(allocate("dose",step,prior,[a,b]),
                                         dose.allocate("dose",step,prior,[a,b]))

    def test_fourth_turn_success_and_ineligible_boundary(self):
        h=Fixture(table())
        for t in range(1,9):
            h.row(t,[dict(verb="SUBMIT" if t%4==0 else "CHECK"),dict(m=0)])
        h.q.seal(90)
        p=h.q.packet(1,0)
        self.assertEqual([b["success"] for b in p["gate"]["blocks"]],[True,True])
        self.assertEqual([b["accepted"] for b in p["gate"]["blocks"]],[True,False])
        self.assertEqual(h.q.summary()[0]["success"],2)
        self.assertEqual(h.q.summary()[1]["starts"],8)
        wrong=h.q.eligible_positions(1)
        wrong[0][0]+=1
        with self.assertRaises(ValueError):
            check_packet(p,0,wrong)
        self.assertEqual(h.q.eligible_positions(1)[0][0],20)

    def test_dose_failure_keeps_original_denominator(self):
        h=Fixture(table("dose"))
        for t in range(1,33):
            h.row(t,[dict(verb="timeout"),dict(verb="skipped")])
        h.q.seal(400)
        self.assertEqual([x["planned_k"] for x in h.q.summary()],[0,0])
        self.assertEqual(h.q.packet(32,0)["sft_offsets"],list(range(1024)))
        self.assertEqual([x["sent"] for x in h.q.summary()],[32,0])

    def test_pilot_export_rejects_early_selection(self):
        h = Fixture(table())
        for t in range(1, 9):
            h.row(t, [dict(verb="CHECK" if t % 2 else "SUBMIT"), {}])
        h.q.seal(90)
        rows, spent = [], 0
        for t in range(1, 9):
            r = h.q.packet(t, spent)["gate"]
            rows.append(r)
            spent += 1024 - r["sft"]
        check_trajectory_order(rows)
        rows[1]["selection_seq"] = rows[0]["blocks"][0]["teacher_seq"] - 2
        with self.assertRaises(ValueError):
            check_trajectory_order(rows)
