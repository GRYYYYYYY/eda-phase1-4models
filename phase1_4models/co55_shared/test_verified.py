import unittest, json, hashlib
from . import review_verified as review_budget
from pair_budget import KEYS
from .verified import Account, PAIR, MAX_OUT, BYTES

class Shared(unittest.TestCase):
    def test_past_slot(self):
        a=Account(9890007)
        a.slot_used=81000000
        a.used=85000000
        for n in (243996,466796,604121):
            why,row=a.offer(n,MAX_OUT)
            self.assertIsNone(why)
            self.assertEqual((row['reserve_micro'],row['slot_reserve_micro']), (0,0))
            self.assertEqual(row['charge_ceiling_micro'], (n+4096)*56+140*MAX_OUT)

    def test_ceiling(self):
        for n in (12034,243996,600000):
            for limit in (8192,32768):
                ceiling=(n+4096)*56+limit*140
                a=Account()
                a.snapshot(42000000,PAIR-ceiling)
                self.assertIsNone(a.offer(n,limit)[0])
                a.snapshot(42000000,PAIR-ceiling+1)
                self.assertEqual(a.offer(n,limit)[0],'pair_budget')
                self.assertEqual(a.inflight,0)

    def test_exact_final_request(self):
        raw=json.dumps(dict(max_tokens=MAX_OUT,messages=[dict(role='user',content='abc')])).encode()
        n=len(raw)
        row=dict(max_output=MAX_OUT,body_sha256=hashlib.sha256(raw).hexdigest())
        ceiling=(n+4096)*56+MAX_OUT*140
        a=Account()
        a.used=a.slot_used=PAIR-ceiling
        self.assertEqual(a.prepare(raw,row,[]),raw)
        self.assertEqual(review_budget.verify(row,a.slot_used,a.used,0),(0,0))
        u=dict(zip(KEYS,(0,n+4096,0,MAX_OUT)))
        row.update(usage=u,**a.settle(u,n,MAX_OUT))
        self.assertEqual(review_budget.charges(row),(ceiling,ceiling))
        self.assertEqual(a.totals()[1],PAIR)
        self.assertEqual(a.offer(100,1)[0],'pair_budget')
        self.assertEqual(a.close()['pending_requests'],0)

    def test_missing_receipt(self):
        a=Account()
        raw=b'{"max_tokens":100,"messages":[]}'
        a.prepare(raw,dict(max_output=100,body_sha256=hashlib.sha256(raw).hexdigest()),[])
        with self.assertRaises(ValueError): a.offer(len(raw),100)
        self.assertIsNone(a.close()['inflight_micro'])

    def test_long_context(self):
        a=Account()
        self.assertEqual(a.offer(1600000,MAX_OUT)[0],"request_cap")
        why,row=a.offer(1600000,MAX_OUT,192000)
        self.assertIsNone(why)
        self.assertEqual(row['charge_ceiling_micro'],(196096*56+32768*140))
        self.assertEqual(row['reserve_micro'],0)
        a.snapshot(0,PAIR-(196096*56+32768*140)+1)
        self.assertEqual(a.offer(1600000,MAX_OUT,192000)[0],"pair_budget")

    def test_prefix_change(self):
        from .meter_prefix import measure
        obj=dict(model='test',messages=[dict(role='user',content='a'*1100000)])
        prev=dict(status=200,stop_reason='tool_use',seq=1,observed='test',booked_micro=10,stream_complete=True,tools=['t'],usage=dict(zip(KEYS,(9,222000,0,12))))
        self.assertIsNone(measure(obj,[],prev))
        obj['messages'] += [dict(role='assistant',content='x'),dict(role='user',content='y')]
        row=dict(prior_tool_result=True,returned=['t'])
        self.assertLess(measure(obj,[prev],row),223000)
        obj['messages'][0]['content']+='b'
        self.assertIsNone(measure(obj,[prev],row))

    def test_prior_gate_replay(self):
        a=Account()
        a.snapshot(242226328,256781847)
        n=706128
        why,row=a.offer(n,32768,145908+128919+31761)
        self.assertIsNone(why)
        self.assertEqual(row['charge_ceiling_micro'],21985824)
        self.assertEqual(row['single_ceiling_micro'],row['charge_ceiling_micro'])
        self.assertEqual(row['reserve_micro'],0)
        self.assertEqual(a.offer(n,32768)[0],'request_cap')
        a.snapshot(242226328,PAIR-21985824)
        self.assertIsNone(a.offer(n,32768,306588)[0])
        a.snapshot(242226328,PAIR-21985824+1)
        self.assertEqual(a.offer(n,32768,306588)[0],'pair_budget')
