"""Synthetic process wiring, no provider, no real data, no device or model load."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

from . import student,live,run
from .student import canonical,digest,checksum
from .test_cpu import Toy,Fixture,fake_visible
from .store import adapter,save_json,load_json
from .update import snapshot


def manifest(precision):
    return dict(student=student.STUDENT,revision=live.REVISION,precision=precision,
                context=2048,shards={str(i):digest(i) for i in range(33)})


def fake_data():
    groups={}
    groups["dev"]=[dict(id=i,kind="edit" if i<48 else "hold" if i<72 else "rebuild",
       project=i%2,visible=fake_visible(50+i),partition="dev") for i in range(96)]
    groups["numeric"]=[dict(id=2*i+j,parent=i,project=i//4,kind="edit" if j else
        ("hold" if i%2 else "rebuild"),partition="numeric",visible=fake_visible(200+2*i+j))
        for i in range(8) for j in range(2)]
    groups["reload"]=[dict(id=i,visible=fake_visible(i+9),partition="reload") for i in range(8)]
    return groups


class Wiring(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        cwd=Path.cwd()
        os.chdir(self.home)
        self.addCleanup(os.chdir,cwd)
        self.fixture=Fixture()
        self.generated=[]
        self.progress=[]
        self.data=fake_data()
        self.resolver=lambda p:self.data[Path(p).stem]

        def cpu_start(m,t,recipe,manifest,origin,hooks,stop_at=None):
            return run.execute(m,t,recipe,origin,hooks,self.fixture,Path("."),stop_at,
                               sampler=self.fixture.sampler)
        for monkey in [patch.object(run,"start",cpu_start),
                       patch.object(live,"read",self.resolver),
                       patch.object(live,"decode",self.fake_decode)]:
            monkey.start()
            self.addCleanup(monkey.stop)

    def fake_decode(self,m,t,p,seed,cap,limit,sample=True):
        self.generated.append((seed,sample))
        return self.fixture.sampler(m,t,p,seed,cap,limit)

    def worker(self,precision="Q4",local=False):
        f=self.fixture
        ids=list(range(96))
        w=live.Live("synth","c"*64,verify=f.verify,select=f.select,ask=f.ask,
              privileged=f.private,score=f.score,precision=precision,manifest=manifest(precision),
              progress=self.progress.append,schedule=(ids,digest(ids)),local_only=local)
        w.m=Toy()
        w.m.base_sha256=w.base
        w.clean=snapshot(w.m)
        w.t=f.t
        return w

    def test_bootstrap_and_comparison(self):
        w=self.worker()
        result=w.bootstrap()
        self.assertEqual(result["warmup"]["sft"],1024)
        self.assertGreater(result["warmup"]["effective"],0)
        self.assertEqual(result["numeric"]["sites"],8)
        self.assertEqual(result["calibrate"]["sites"],96)
        self.assertEqual(len(self.generated),104)
        root=w.root/"calibration"
        rec=load_json(root/"records.json")
        self.assertEqual(load_json(root/"complete.json")["sha256"],digest(rec))
        self.assertEqual(load_json(root/"policy.json")["policy_before"],result["warmup"]["policy_after"])
        self.assertEqual(self.fixture.calls,[])
        retry=w.bootstrap()
        self.assertEqual(retry["calibrate"]["records_sha256"],result["calibrate"]["records_sha256"])
        self.assertEqual(len(self.generated),104)
        w.close()
        b=self.worker("B16")
        pair=b.numeric()
        self.assertEqual(pair["action_flips"],0)
        self.assertEqual(pair["top1"],1)
        self.assertAlmostEqual(pair["gradient_cosine_mean"],1,places=5)
        with self.assertRaises(ValueError):
            b.warmup()
        self.assertFalse(any("attempt\"" in canonical(x) or "visible" in canonical(x) for x in self.progress))

    def test_interrupted_calibration(self):
        w=self.worker()
        w.warmup()
        call=w.hooks["verify"]
        def crash(row,a):
            if row["id"]==3:
                raise InterruptedError("SYNTHETIC_PRIVATE")
            return call(row,a)
        w.hooks["verify"]=crash
        with self.assertRaises(InterruptedError):
            w.calibrate()
        self.assertEqual(len(self.generated),4)
        self.assertNotIn("SYNTHETIC_PRIVATE",(w.root/"status.json").read_text())
        self.assertFalse((w.root/"calibration"/"records.json").exists())
        self.worker().calibrate()
        self.assertEqual(len(self.generated),96)

    def test_short_and_withdraw(self):
        w=self.worker()
        w.warmup()
        result=w.short("W4-K",teacher="deepseek-flash",stop_at=1)
        self.assertEqual(result["sent"],2)
        self.assertFalse(result["complete"])
        w=self.worker()
        final=w.short("W4-K",teacher="deepseek-flash")
        self.assertEqual(final["sent"],8)
        self.assertEqual(len(self.fixture.calls),8)
        with self.assertRaises(ValueError):
            w.short("W3",teacher="deepseek-v4-pro")
        cold=self.worker()
        out=cold.withdraw("W4-K")
        self.assertEqual(out["policy_after"],final["policy_after"])
        self.assertEqual(out["teacher_free_reload_count"],8)
        self.assertEqual(len(self.fixture.calls),8)
        self.assertTrue(all(not x[1] for x in self.generated))
        n=len(self.generated)
        self.worker().withdraw("W4-K")
        self.assertEqual(len(self.generated),n)

    def test_local_and_device_guard(self):
        w=self.worker(local=True)
        w.warmup()
        with self.assertRaises(ValueError):
            w.calibrate()
        with self.assertRaises(ValueError):
            w.short("W4-K",teacher="deepseek-flash")
        self.assertEqual(w.short("P+",steps=1)["sent"],0)
        self.assertEqual(w.short("O-hard",steps=1)["sent"],0)
        self.assertFalse(self.fixture.calls)
        w.close()
        with self.assertRaises(ValueError):
            w.load()
        fresh=self.worker()
        fresh.m=None
        with self.assertRaises(ValueError):
            fresh.load()

    def test_profile_scope(self):
        from .slots import assemble
        from .update import optimizer, train_step
        f=self.fixture
        model=Toy()
        plan,_=f.step(1,False)
        rows,_=assemble(f.bank,plan,"W2+",[],{})
        opt=optimizer(model)
        calls=[]
        train_step(model,opt,rows,first_micro_done=lambda:calls.append(1))
        self.assertEqual(calls,[1])

    def test_j_paths(self):
        query=dict(id="1"*32,visible=fake_visible(0),max_new_tokens=8,seed=17,do_sample=False)
        base=self.home/"alternate"
        adapters=self.home/"lookup"
        adapter_path=adapters/query["id"]/"adapter.safetensors"
        adapter(adapter_path,snapshot(Toy()))
        data=dict(manifest("Q4"),adapters={query["id"]:checksum(adapter_path)})
        save_json(adapters/"base.json",data)
        for default in (False,True):
            sink=io.StringIO()
            with patch.dict(os.environ,{} if default else dict(J_BASE=str(base),J_ADAPTERS=str(adapters)),
                            clear=True),patch.object(student,"_wire",sink,create=True), \
                patch.object(student.sys,"stdin",io.StringIO("" if default else canonical(query)+"\n")), \
                patch.object(student,"tokenizer",return_value=self.fixture.t) as tok, \
                patch.object(student,"load_student",return_value=(Toy(),{})) as model, \
                patch.object(student,"decode",return_value=dict(text="?",tokens=2)), \
                patch.object(Path,"read_text",return_value=canonical(data),autospec=True) as read:
                student.main()
            expected=Path("/base") if default else base
            self.assertEqual(read.call_args.args[0],(Path("/adapters") if default else adapters)/"base.json")
            tok.assert_called_once_with(expected)
            model.assert_called_once_with(expected,data)
            replies=[json.loads(x) for x in sink.getvalue().splitlines()]
            self.assertEqual(len(replies),1 if default else 2)
            self.assertTrue(all(x["teacher_requests"]==x["teacher_forwards"]==0 for x in replies))


if __name__=="__main__":
    unittest.main()
