"""Only synthetic input. Reference tools are used exclusively for differential tests."""
import json
import math
import random
import unittest

from .choice import select,order,ordered,visit,decision,selected_state
from .trajectory import digest
from offline_reference import features


def flat():
    return [dict(state=digest(i),U="0",F=0,D=0,R=0,U_missing=True,D_missing=True) for i in range(8)]


class Rank(unittest.TestCase):
    def compare(self,v,seed=17,t=1):
        actual=select(seed,t,v)
        ref=features(v,seed,t)
        ref["scores"]=ref.pop("ticks")
        self.assertEqual(actual,ref)
        return actual

    def test_all_and_partial_ties(self):
        v=flat()
        a=self.compare(v)
        self.assertEqual(a["order"],[[2,0,1,3],[5,6,4,7]])
        self.assertEqual(a["critical"],a["random"])
        self.assertEqual(a["top_count"],[4,4])
        for i in (0,1,4,6):
            v[i]["F"]=1
        z=self.compare(v)
        self.assertEqual(z["critical"],[0,6])
        self.assertEqual(z["top_count"],[2,2])
        self.assertEqual(select(17,1,ordered(reversed(list(enumerate(v))))),z)
        self.assertEqual(self.compare(v[::-1]),select(17,1,v[::-1]))
        with self.assertRaises(ValueError):
            ordered([(0,x) for x in v])

    def test_tick_boundary_and_differential(self):
        v=flat()
        v[0].update(U="0.00000000125",U_missing=False)
        v[1].update(U="0.000000001249999",U_missing=False)
        self.assertEqual(self.compare(v)["scores"][:2],[1,0])
        rng=random.Random(33)
        for seed in (17,29,43):
            for t in range(1,129):
                v=flat()
                for r in v:
                    r.update(U=f"{rng.random():.24f}",F=rng.randrange(2),D=rng.randrange(2),
                             R=rng.randrange(2),D_missing=False,U_missing=False)
                self.compare(v,seed,t)

    def test_reject_malformed(self):
        for bad in (dict(state=digest(1)),dict(state="0"*64),dict(U="0.01"),dict(U=1),
                    dict(U="1.1",U_missing=False),dict(F=True),dict(D=1),dict(R=3),dict(id=1),
                    dict(D_missing=1),dict(U_missing=0),dict(U="1e-1"),dict(U="0."+"1"*25)):
            v=flat()
            v[0].update(bad)
            with self.assertRaises(ValueError):
                select(17,1,v)
        for args in ((17,0),(True,1),(17,False)):
            with self.assertRaises(ValueError):
                order(*args)

    def test_entropy_complete_value_positions_and_failures(self):
        a=dict(action="SUBMIT",evidence_ref="X")
        raw=json.dumps(a,separators=(",",":"))
        ids=list(raw.encode())
        ent=[0.]*len(ids)
        for j in (raw.index("S"),raw.index("X")):
            ent[j]=math.log(256)
        base=dict(state=digest("V"),public_check="UNKNOWN",source="a",artifact_source="b",
                  dependency="c",artifact_dependency="c",raw=raw,evidence_ref="X",finish_reason="stop",
                  parse=json.loads,output_ids=ids,entropy_ids=ids,entropies=ent,vocab_size=256,
                  token_bytes=lambda i:bytes([i]),entropy_unit="nats",entropy_source="raw_logits")
        v=visit(**base)
        self.assertAlmostEqual(float(v["U"]),2/7)
        self.assertEqual((v["R"],v["F"],v["D"]),(1,1,1))
        for change in (dict(entropy_ids=ids[::-1]),dict(token_bytes=lambda i:b"!"),
                       dict(entropies=[float("nan")]*len(ids)),dict(entropy_unit="bits")):
            x=visit(**dict(base,**change))
            self.assertEqual((x["U"],x["U_missing"],x["R"]),("0",True,1))
        invalid=[]
        for i in range(8):
            x=visit(**dict(base,raw="invalid",dependency=None,state=digest(i)))
            self.assertEqual((x["R"],x["U_missing"],x["D"],x["D_missing"]),(0,True,0,True))
            invalid.append(x)
        self.assertEqual(self.compare(invalid)["critical"],[2,5])

    def test_policy_and_two_selected_only(self):
        v=flat()
        v[1]["F"]=v[4]["F"]=1
        s=digest("s0")
        for arm in "CDE":
            record=decision(arm,17,1,v,s0=s,sampler=s,before=s)
            def call(layer):
                return selected_state(record,v,layer,s0=s,before=s,selection_seq=10,last_commit_seq=0)
            allowed=[call(i)[0] for i in (0,1)]
            self.assertEqual(allowed,[1,4] if arm=="E" else [2,5])
            with self.assertRaises(ValueError):
                call(2)
            val=v[0]["state"]
            v[0]["state"]=digest("switched")
            with self.assertRaises(ValueError):
                call(0)
            v[0]["state"]=val
        for arm in "CDE":
            with self.assertRaises(ValueError):
                decision(arm,17,2,v,s0=s,before=s,sampler=digest("wrong"))
