"""Replay the local fixture through the live body, budget and TLS boundaries, with a fake transport."""
import unittest, tempfile, copy, json, hashlib, base64
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from email.message import Message
import forward,checks,core,manage
from checks import here,request,channel,Account
from pair_budget import KEYS

def fixture(i):
    req=core.load(here/f'dry1/test-{i}.json')
    data=base64.b64decode(req['body'])
    req['sha']=hashlib.sha256(data).hexdigest()
    return req,data
class Replay(unittest.TestCase):
    def setUp(self):
        self.slot=core.SLOTS[0]
        self.req,self.data=fixture(1)
    def test_scope(self):
        h,row=request(self.req,[],self.slot,self.data)
        assert row["max_output"]==32768
        for change in [dict(model='other'),dict(stream=False),dict(provider={}),dict(output_config={'effort':'low'}),
                      dict(tools=[]),dict(messages=[dict(role='user',content='other')])]:
            data=json.dumps(dict(json.loads(self.data),**change)).encode()
            with self.assertRaises(ValueError):
                request(dict(self.req,sha=hashlib.sha256(data).hexdigest()),[],self.slot,data)
        with self.assertRaisesRegex(ValueError,'prompt'):request(self.req,[],core.SLOTS[1],self.data)
    def test_tool_link(self):
        req,data=fixture(2)
        r=core.load(here/'dry1/result-1.json')
        r['body_sha256']=self.req['sha']
        h,row=request(req,[r],self.slot,data)
        assert row['prior_tool_result'] and row['returns_success']
        r['tools']=[]
        with self.assertRaisesRegex(ValueError,'tool_link'):request(req,[r],self.slot,data)
        r['body_sha256']=req['sha']
        with self.assertRaisesRegex(ValueError,'duplicate'):request(req,[r],self.slot,data)
    def test_no_resend(self):
        for err in ('lost','missing','overrun','ok'):
            with tempfile.TemporaryDirectory() as path,patch.object(channel,'connect') as conn,patch.object(channel,'auth',return_value={'Authorization':'Bearer local-only-unusable'}),patch.object(checks,'snapshot',return_value=None):
                dst=Path(path)
                meter=SimpleNamespace(account=Account(),observe=lambda x:None)
                def post(*a,**kw):
                    assert (dst/'post-1.json').exists() and meter.account.inflight>0
                    if err=='lost':raise TimeoutError()
                con=conn.return_value
                con.request.side_effect=post
                con.sock.version.return_value='TLSv1.3'
                resp=con.getresponse.return_value
                resp.status=200
                resp.headers=Message()
                resp.headers['Content-Type']='text/event-stream'
                usage=dict(zip(KEYS,(200,0,12,32769 if err=='overrun' else 45)))
                if err=='missing':usage.pop('output_tokens')
                msg=dict(type='message_start',message=dict(model=channel.MODEL,id='offline',usage=usage))
                resp.read.return_value=('data: '+json.dumps(msg)+'\n'+'data: {"type":"message_stop"}\n').encode()
                a=(self.req,self.data,[],self.slot,meter,dst)
                if err=='ok':
                    assert forward.forward(*a)['status']==200 and meter.account.inflight==0
                else:
                    with self.assertRaises((TimeoutError,ValueError)):forward.forward(*a)
                    assert meter.account.inflight>0
                    with self.assertRaises(ValueError):meter.account.offer(10,100)
                self.assertEqual(con.request.call_count,1)

    def test_local_denial_no_connection(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(channel,"connect") as connect, \
                patch.object(channel,"auth") as auth, patch.object(checks,"snapshot",return_value=None):
            meter=SimpleNamespace(account=Account(),observe=lambda x:None)
            meter.account.snapshot(47_999_999,47_999_999)
            dst=Path(tmp)
            with self.assertRaisesRegex(ValueError,"slot_budget"):
                forward.forward(self.req,self.data,[],self.slot,meter,dst)
            auth.assert_not_called()
            connect.assert_not_called()
            self.assertFalse((dst/"post-1.json").exists())
            self.assertEqual(core.load(dst/"response-1.json")["max_output"],8192)
            self.assertEqual(meter.account.inflight,0)

    def test_adjust_once_then_output_stop(self):
        from gate_control import completed, receive, read_stop
        from review_budget import verify, charges
        original=json.loads(self.data)
        original["metadata"]={"fixture":"x"*450000}
        data=json.dumps(original,separators=(",",":")).encode()
        req=dict(self.req,sha=hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as tmp, patch.object(channel,"connect") as connect, \
                patch.object(channel,"auth",return_value={"Authorization":"Bearer mock-only-no-provider"}), \
                patch.object(checks,"snapshot",return_value=None):
            dst=Path(tmp)
            account=Account()
            account.snapshot(18_000_000,18_000_000)
            meter=SimpleNamespace(account=account,observe=lambda x:None)
            conn=connect.return_value
            conn.sock.version.return_value="TLSv1.3"
            resp=conn.getresponse.return_value
            resp.status=200
            resp.headers=Message()
            resp.headers["Content-Type"]="text/event-stream"
            msg=dict(type="message_start",message=dict(model=channel.MODEL,id="mock-output",usage=dict(zip(KEYS,(200,0,3,16384)))))
            resp.read.return_value=('data: '+json.dumps(msg)+'\ndata: {"type":"message_delta","delta":{"stop_reason":"max_tokens"}}\ndata: {"type":"message_stop"}\n').encode()
            prior=[]
            reply=forward.forward(req,data,prior,self.slot,meter,dst)
            self.assertEqual(conn.request.call_count,1)
            wire=conn.request.call_args.kwargs["body"]
            self.assertEqual(json.loads(wire),dict(original,max_tokens=16384))
            record=prior[0]
            self.assertEqual(hashlib.sha256(wire).hexdigest(),record["body_sha256"])
            self.assertEqual(record["client_sha256"],req["sha"])
            verify(record,0,0,0)
            charges(record)
            self.assertEqual(account.inflight,0)
            marked=completed(reply,record,channel.MODEL,account.inflight)
            receive(dst,1,marked)
            self.assertEqual(read_stop(dst),dict(seq=1,reason="max_tokens",inflight=0))
            for bad in (dict(record,observed="other"),dict(record,stream_complete=False),
                        dict(record,booked_micro=0)):
                with self.assertRaises(ValueError):completed(reply,bad,channel.MODEL,0)
            with self.assertRaises(ValueError):completed(reply,record,channel.MODEL,1)

            # Transient synthetic accounting exercise only. No study records are imported.
            import review,review_budget
            vm=dst/"A"
            (vm/"raw").mkdir(parents=True)
            def put(path,obj):
                path.write_text(json.dumps(obj))
            put(dst/"start.json",dict(input_sha256=record["prompt_sha256"]))
            put(dst/"public.jsonl",dict(type="output_limited",reason="max_tokens",seq=1))
            put(vm/"closed.json",dict(requests=1))
            put(vm/"stopped.json",dict(sequence=1,code="max_tokens",forwarded=True))
            put(vm/"binding.json",dict(attempt=dst.name))
            put(vm/"raw/manifest.json",{})
            put(vm/"budget.json",dict(account.close(),final_meter_observed=True))
            billing=review.book(dst,vm)
            self.assertFalse(billing["transport_complete"])
            self.assertEqual(billing["gate_closed"],"max_tokens")
            self.assertEqual(billing["gateway_posts"],1)
            put(vm/"review.json",dict(billing,sealed=True,reviewed=True,recomputed=True,
                manifest=review_budget.sha(vm/"raw/manifest.json")))
            proof=review_budget.exposure(dst,dst)
            self.assertEqual(proof["hold_for_A_micro"],20_000_000)
            put(dst/"response-1.json",dict(record,slot_booked_micro=1))
            with self.assertRaises(AssertionError):
                review_budget.exposure(dst,dst)

if __name__=='__main__':unittest.main()
