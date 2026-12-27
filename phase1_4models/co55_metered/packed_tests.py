"""Isolated fault injection against the staged modules. A real channel is never used."""
import base64
from contextlib import ExitStack
from decimal import Decimal
from email.message import Message
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import checks, core, forward, gate_control, review, review_budget, work_control
from checks import here, channel, Account
from journal import Journal
from host import Boundary
from pair_budget import KEYS
from test_offline import fixture

sha=lambda b:hashlib.sha256(b).hexdigest()


class Packed(TestCase):
    def setUp(self):
        assert not os.getenv('SSY_AUTH_FILE')
        self.slot = core.SLOTS[1]
        self.scope = core.load(here/'scope.json')
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.dir=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.db=self.dir/'test.sqlite3'
        self.log=Journal.create(self.db,prior_posts=self.scope['previous_posts'],prior_tools=self.scope['previous_tools'],
                                prior_point=self.scope['workpoint'],past_bodies=core.load(here/'ancestors.json')['legacy'])
        self.stack.callback(self.log.close)
        self.barrier=Boundary(self.log,self.scope)
        self.req,self.data=fixture(1)
        self.account=Account()
        self.meter=SimpleNamespace(barrier=self.barrier,account=self.account,observe=lambda _:None)
        con=self.stack.enter_context(patch.object(channel,'connect')).return_value
        self.stack.enter_context(patch.object(channel,'auth',return_value={'Authorization':'Bearer not-a-real-provider-token'}))
        self.stack.enter_context(patch.object(checks,'snapshot',return_value=None))
        self.conn=con
        self.conn.sock.version.return_value='TLSv1.3'
        self.resp=con.getresponse.return_value
        self.resp.headers=Message()
        self.resp.status=200
        self.resp.headers['Content-Type']='text/event-stream'
        self.usage(50)
        self.prior=[]

    def usage(self,inputs):
        msg=dict(type='message_start',message=dict(id='offline-only',model=channel.MODEL,
            usage=dict(zip(KEYS,(1,inputs,0,1000)))))
        self.resp.read.return_value=('data: '+json.dumps(msg)+'\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\ndata: {"type":"message_stop"}\n').encode()

    def send(self):
        return forward.forward(self.req,self.data,self.prior,self.slot,self.meter,self.dir)

    def test_paths(self):
        for m in ['budget_v2','review_budget','review','journal','host','control_extra','lineage','forward','pair_broker',
                  'gate_control','meter_prefix','work_control','wire','checks']:
            self.assertEqual(Path(__import__(m).__file__).resolve().parent,here)
        for source,f in (('account.py','budget_v2.py'),('review.py','review_budget.py'),('host.py','host.py'),('journal.py','journal.py')):
            self.assertEqual((here/f).read_bytes(),(core.ROOT/'co55_metered'/source).read_bytes())
        self.assertEqual(Path(__import__('pair_budget').__file__).resolve(),core.ROOT/'pair_budget.py')
        self.assertIs(review.review_budget,review_budget)
        self.assertIs(__import__('host').review,review_budget)
        self.assertIs(__import__('budget_v2').measure,__import__('meter_prefix').measure)
        self.assertIs(checks.Account,__import__('budget_v2').Account)
        self.assertNotEqual((here/'review.py').read_bytes(),(here/'review_budget.py').read_bytes())
        for code in ['slot_budget','pair_budget','request_cap']:
            self.assertNotIn('budget_stop',gate_control.refusal({},code,1,0))

    def test_unmodified_above_all_and_recomputed(self):
        # The actual post exceeds its forecast as well as all three old thresholds.
        self.usage(800000)
        sc=self.scope
        account=self.account
        account.previous=sc['previous_carry_micro']
        account.used=sc['previous_usage_micro']
        account.slot_used=sc['previous_slot_micro']
        account.snapshot(400_000_000,510_000_000)
        self.assertEqual(self.send()['status'],200)
        self.assertEqual(self.conn.request.call_count,1)
        self.assertEqual(self.conn.request.call_args.kwargs['body'],self.data)
        row=self.prior[0]
        self.assertEqual((row['max_output'],row['requested_output']),(32768,32768))
        self.assertGreater(row['booked_micro'],42_000_000)
        self.assertGreater(row['booked_micro'],row['charge_ceiling_micro'])
        self.assertEqual(row['meter_warning'],'estimate_exceeded')
        self.assertIn('METER_WARNING',[r['code'] for r in self.log.outbox()])
        self.assertEqual((row['reserve_micro'],row['slot_reserve_micro']),(0,0))
        self.assertIsNone(account.offer(2_200_000,32768)[0])
        self.assertIsNone(self.log.pending())
        self.assertEqual(review_budget.charges(row)[0],44_940_028)
        vm=self.dir/'B'
        vm.mkdir()
        checks.save(self.dir/'start.json',dict(input_sha256=row['prompt_sha256']))
        checks.save(vm/'closed.json',dict(requests=1))
        checks.save(vm/'budget.json',dict(account.close(),final_meter_observed=True))
        audit=review.book(self.dir,vm)
        self.assertEqual(audit['estimate_cny'],[28.140028,44.940028])
        self.assertTrue(audit['transport_complete'])
        self.assertIsNone(audit['gate_closed'])
        self.assertEqual(audit['local_reductions'],0)

    def test_sides_of_old_thresholds(self):
        for amount in (42_000_000,48_000_000,300_000_000):
            for shift in (-1,0,1):
                a=Account()
                a.snapshot(amount+shift,amount+shift)
                for n in (500,668078,1_000_000,2_940_000):
                    why,q=a.offer(n,32768)
                    self.assertIsNone(why)
                    self.assertEqual(q['reserve_micro'],0)
                    self.assertEqual(q['slot_reserve_micro'],0)
        for inputs in (747000,748000):
            a=Account()
            row=dict(body_sha256=sha(self.data),max_output=32768)
            a.prepare(self.data,row,[])
            usage=dict(zip(KEYS,(1,inputs,0,1000)))
            row.update(usage=usage,**a.settle(usage,len(self.data),32768))
            self.assertEqual(review_budget.charges(row)[0]>42_000_000,inputs==748000)
            self.assertIsNone(a.offer(600,32768)[0])

    def test_precommit_exception(self):
        def stop(path,row):
            if path.name.startswith('post-'):raise OSError('pre-send')
            checks.save(path,row)
        with patch.object(forward,'save',stop),self.assertRaises(OSError):
            self.send()
        self.conn.request.assert_not_called()
        self.assertTrue(self.barrier.reconcile_required())
        self.assertEqual(self.log.begin(self.scope['previous_posts']+1,sha(self.data)),'RECONCILE')
        # The instrumented transport proves no write was made in this fixture only.
        self.log.confirm_local_rejection(self.scope['previous_posts']+1,sha(self.data),sha(b'fixture transport count=0'))
        self.assertIsNone(self.log.pending())

    def test_post_exception_and_restart(self):
        self.conn.getresponse.side_effect=TimeoutError('synthetic')
        with self.assertRaises(TimeoutError):
            self.send()
        self.assertEqual(self.conn.request.call_count,1)
        second=Journal(self.db)
        self.stack.callback(second.close)
        self.assertTrue(Boundary(second,self.scope).reconcile_required())
        self.assertEqual(second.begin(self.scope['previous_posts']+1,sha(self.data)),'RECONCILE')
        self.assertEqual(len([x for x in second.outbox() if x['code']=='REQUEST_UNCERTAIN']),1)
        self.assertEqual(self.conn.request.call_count,1)

    def test_fsynced_response_restart(self):
        with patch.object(self.barrier,'after_verified_response',side_effect=OSError('interrupted')),self.assertRaises(OSError):
            self.send()
        second=Journal(self.db)
        self.stack.callback(second.close)
        new=Boundary(second,self.scope)
        self.assertTrue(new.reconcile_required())
        self.assertEqual(new.after_verified_response(self.dir/'response-1.json'),'RECORDED')
        self.assertEqual(new.after_verified_response(self.dir/'response-1.json'),'ALREADY_RECORDED')
        self.assertEqual(second.begin(self.scope['previous_posts']+1,sha(self.data)),'ALREADY_RECORDED')
        self.assertEqual(self.conn.request.call_count,1)

    def test_history_and_startup(self):
        d=core.load(here/'ancestors.json')
        for digest in d['legacy']:
            self.assertEqual(self.log.begin(d['posts']+1,digest),'DUPLICATE_BODY')
        with self.assertRaises(FileExistsError):Journal.create(self.db,prior_posts=0,prior_tools=0)
        with (self.dir/'lock').open('a') as one,(self.dir/'lock').open('a') as two:
            fcntl.flock(one,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):fcntl.flock(two,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.conn.request.assert_not_called()

    def test_corrupt_and_repair(self):
        name='test'
        record=dict(attempt=name,tool=1,point=None,outcome=dict(exit=1,signals=['import_error'],
            failure_key=sha(b'fast-error'),command_hash=sha(b'c'),result_hash=sha(b'r')))
        prior=[dict(tools=['a','b'],body_sha256=sha(b'x'))]
        def boundary():
            return work_control.boundary(self.dir,record,name,prior,self.account,True,self.barrier)
        self.assertFalse(boundary())
        self.assertEqual(self.log.head()['point'],self.scope['workpoint'])
        self.assertEqual({e['code'] for e in self.log.outbox()},{'TOOL_ERROR','CHECKPOINT_FAILED'})
        record['point']=sha(b'recovered')
        record['outcome'].update(retried=1,design=sha(b'design'),temporary=sha(b'tmp'),members=1,skipped=0)
        self.assertFalse(boundary())
        self.assertEqual(self.log.head()['point'],record['point'])
        record.update(tool=2,point=sha(b'two'))
        self.assertTrue(boundary())
        self.assertTrue((self.dir/'paused-2.json').is_file())
        checks.save(self.dir/'binding.json',dict(attempt=name))
        work_control.control(self.dir,'resume')
        self.assertFalse(boundary())
        unseen=self.log.outbox()
        self.log.deliver(lambda _:False)
        self.assertEqual(unseen,self.log.outbox())
        self.log.deliver(lambda _:True)
        self.assertFalse(self.log.outbox())
        self.conn.request.assert_not_called()

    def test_offline_reconciliation_verified_only(self):
        from co55_metered.reconcile import reconcile
        scope=dict(self.scope,previous_slot_micro=0,previous_usage_micro=0,previous_carry_micro=0)
        with patch.object(self.barrier,'after_verified_response',side_effect=OSError('power lost')),self.assertRaises(OSError):
            self.send()
        file=self.dir/'response-1.json'
        content=file.read_bytes()
        bad=dict(json.loads(content),message_sha256='invalid')
        file.write_text(json.dumps(bad))
        with self.assertRaises(ValueError):reconcile(self.log,scope,self.dir)
        self.assertIsNotNone(self.log.pending())
        file.write_bytes(content)
        self.assertEqual(reconcile(self.log,scope,self.dir),'RECORDED')
        self.assertEqual(reconcile(self.log,scope,self.dir),'CLEAR')
        self.assertEqual(self.conn.request.call_count,1)
