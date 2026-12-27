"""No HTTP, VM, credentials or solver. Exercise the actual host and metering API together."""
from hashlib import sha256
from pathlib import Path
import json
import tempfile
import unittest

from co55_shared.verified import Account as Historical
from .account import Account
from .host import Boundary, MODEL
from .journal import Journal, POLICY, SLOT
from . import review

def sha(raw):
    return sha256(raw).hexdigest()

class Wiring(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)
        self.db=self.dir/'history.db'
        self.log=Journal.create(self.db,prior_posts=222,prior_tools=285)
        self.addCleanup(self.log.close)
        self.scope=dict(route='CO55',slots=[SLOT],official=False,policy=POLICY,paid_retries=False,
                        concurrency=1,reserve_micro=0,single_cny=None,slot_cny=None,pair_cny=None,
                        previous_posts=222,previous_tools=285)
        self.host=Boundary(self.log,self.scope)
        self.data=json.dumps(dict(model=MODEL,messages=[dict(role='user',content='x'*780000)],
                                  max_tokens=32768)).encode()
        self.row=dict(seq=1,body_sha256=sha(self.data),max_output=32768)
        self.a=Account(previous=330_000_000)
        self.a.prepare(self.data,self.row,[])

    def test_legacy_comparison(self):
        old=Historical()
        self.assertEqual(old.offer(len(self.data),32768)[0],'request_cap')
        old.snapshot(0,300_000_000)
        self.assertEqual(old.offer(100,32768)[0],'pair_budget')
        review.verify(self.row,0,0,330_000_000)
        self.assertEqual(self.host.before_post(self.row,self.data),'SEND_ONCE')
        usage=dict(input_tokens=20,cache_creation_input_tokens=770000,cache_read_input_tokens=0,output_tokens=1000)
        self.row.update(status=200,observed=MODEL,stream_complete=True,usage=usage,
                        **self.a.settle(usage,len(self.data),32768))
        self.assertGreater(self.row['booked_micro'],42_000_000)
        f=self.dir/'response-1.json'
        f.write_text(json.dumps(self.row))
        self.assertEqual(self.host.after_verified_response(f),'RECORDED')
        self.assertEqual(self.host.after_verified_response(f),'ALREADY_RECORDED')
        self.host.after_boundary(1,sha(b'point'),1)
        self.assertEqual(self.log.outbox()[0]['code'],'TOOL_ERROR')
        self.assertEqual(self.log.head()['posts'],223)
        self.assertEqual(self.log.head()['tools'],286)
        self.assertIsNone(self.a.offer(3000000,32768)[0])
        self.assertEqual(self.a.close()['pending_requests'],0)

    def test_lost_response(self):
        self.host.before_post(self.row,self.data)
        self.log.close()
        reopened=Journal(self.db)
        self.addCleanup(reopened.close)
        restarted=Boundary(reopened,self.scope)
        self.assertTrue(restarted.reconcile_required())
        with self.assertRaisesRegex(ValueError,'RECONCILE'):
            restarted.before_post(self.row,self.data)
        self.assertEqual([x['code'] for x in reopened.outbox()],['REQUEST_UNCERTAIN'])
        self.assertEqual(reopened.head()['posts'],222)

    def test_corrupt_response(self):
        self.host.before_post(self.row,self.data)
        f=self.dir/'response-1.json'
        f.write_text(json.dumps(dict(self.row,status=200,observed=MODEL,stream_complete=False)))
        with self.assertRaises(ValueError):
            self.host.after_verified_response(f)
        self.assertTrue(self.host.reconcile_required())
        self.assertEqual(len(self.log.outbox()),1)

    def test_scope_and_body(self):
        for invalid in [dict(official=True),dict(route='XS61'),dict(slots=[SLOT[:-1]+'A']),
                        dict(single_cny=42),dict(pair_cny=300),dict(policy='settled_usage_only'),
                        dict(paid_retries=True),dict(concurrency=2),dict(previous_tools=286)]:
            with self.assertRaises(ValueError):
                Boundary(self.log,dict(self.scope,**invalid))
        with self.assertRaises(ValueError):
            self.host.before_post(self.row,self.data+b' ')
        self.assertIsNone(self.log.pending())
