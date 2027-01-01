"""Only protocol arithmetic at larger scales. No synthetic rows leave the test directory."""
from dataclasses import asdict, replace
import contextlib
import io
import tempfile
import unittest

from ..online import selection
from ..run import path_for
from ..store import save_json
from ..student import checksum, digest
from ..test_live import manifest
from . import Post
from .plan import MAIN
from .test_post import PLAN, SEAL


class Structure(unittest.TestCase):
    def check_layout(self, root, plan):
        post=Post(plan, gpfs=root, manifest=manifest("Q4"))
        from .. import matrix_check as checker
        heads={}
        seq=0
        for seed in plan.seeds:
            for arm in MAIN:
                recipe=plan.recipe(arm,seed,post.low,"f"*64,SEAL)
                events=[]
                before=digest(["structural-fixture",0])
                for n in range(1,plan.steps+1):
                    key=recipe.key(n,before)
                    visits=[] if arm=="W2+" else [dict(score=i/8,state_sha256=digest(i)) for i in range(8)]
                    event=selection(key,visits,[])
                    seq+=1
                    blocks=[dict(id=i,accepted=True,targets=1,send_seq=seq+j+1)
                            for j,i in enumerate(event["selected"])]
                    after=digest(["structural-fixture",key])
                    events.append(dict(key,policy_after=after,sites=len(visits),scores=event["scores"],
                           selected=event["selected"],selection_seq=seq,blocks=blocks,sft=1024-len(blocks)))
                    seq+=len(blocks)
                    before=after
                head=dict(bind=digest(asdict(recipe)),events=events)
                heads[recipe]=head
                save_json(root/"checkpoints"/path_for(recipe)/"commit.json",head)
        pilot=[r for r in heads if r.seed==17]
        journal=root/"train/steps.jsonl"
        journal.parent.mkdir(parents=True)
        self.assertEqual(post._matrix(pilot,heads)[0],plan.steps*4)
        first=journal.read_bytes()
        n,sha=post._matrix(list(heads),heads)
        self.assertTrue(journal.read_bytes().startswith(first))
        self.assertEqual(n,4*plan.steps*len(plan.seeds))
        with contextlib.redirect_stdout(io.StringIO()):
            rows,selected,_,sent=checker.audit(journal,SEAL,list(plan.seeds),plan.steps,plan.teacher)
        self.assertEqual((rows,selected,sent),(n,3*n,3*n))
        if len(plan.seeds)>1:
            with self.assertRaises(ValueError):
                post._matrix(pilot,heads)
            self.assertEqual(checksum(journal),sha)

    def test_export_layouts(self):
        from pathlib import Path
        for steps,seeds in [(64,(17,)),(128,(17,)),(128,(17,29,43))]:
            with self.subTest(steps=steps,seeds=seeds),tempfile.TemporaryDirectory() as tmp:
                self.check_layout(Path(tmp),replace(PLAN,steps=steps,seeds=seeds))


if __name__=="__main__":
    unittest.main()
