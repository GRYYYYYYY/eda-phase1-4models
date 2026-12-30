"""Offline sender, stream latency, interrupted handoff and grant checks."""
import asyncio,hashlib,json,os,socket,sys,time,tempfile
from pathlib import Path
T=Path(__file__).resolve().parent
sys.path[:0]=[str(T/'code'),str(T/'fixtures')]
from minimal import Relay,MODEL,TOOL,digest
from aiohttp import web,ClientSession
import mock_cli

async def case(kind):
    with tempfile.TemporaryDirectory() as scratch:
        out=Path(scratch)/'meter'
        reqs=[]
        first_seen=asyncio.Event()
        async def reply(req):
            assert req.headers['Authorization']=='Bearer upstream-dummy'
            assert (out/'1.intent').is_file()
            body=await req.read()
            reqs.append(body)
            resp=web.StreamResponse(headers={'Content-Type':'text/event-stream','request-id':'synthetic'})
            await resp.prepare(req)
            await resp.write(wire[:41])
            await asyncio.wait_for(first_seen.wait(),3)
            if kind=='abandon':await asyncio.sleep(.10)
            await resp.write(wire[41:])
            return resp
        app=web.Application()
        app.router.add_post("/api/v1/messages",reply)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        await web.TCPSite(runner,"127.0.0.1",0).start()
        base="http://127.0.0.1:%d/api"%runner.addresses[0][1]
        wire=b''.join(mock_cli.response(1,[],text='x'*68000)[1])
        if kind=='cut':wire=wire[:-80]
        raw=json.dumps(dict(model=MODEL,stream=True,max_tokens=32768,tools=[dict(name=TOOL)],output_config=dict(effort='high'),
            messages=[dict(role="user",content="fixture")],extension_not_required={})).encode()
        try:
            async with Relay(out,base,'upstream-dummy',time.monotonic()+12,digest(b'fixture'),permit=lambda:True) as gate,ClientSession() as cli:
                addr=gate.base+'/v1/messages?beta=true'
                h={'Authorization':'Bearer '+gate.local,'Content-Type':'application/json'}
                resp=await cli.post(addr,data=raw,headers=h)
                piece=await resp.content.readexactly(41)
                assert piece==wire[:41]
                other=await cli.post(addr,data=raw,headers=h)
                assert other.status==400
                if kind=='abandon':
                    resp.close()
                first_seen.set()
                if kind=='clean':assert piece+await resp.read()==wire
                await asyncio.wait_for(gate.done.wait(),3)
                assert (await cli.post(addr,data=raw.replace(b'true',b'false'),headers=h)).status==400
                assert (await cli.post(addr,data=raw,headers=h)).status==400
                assert reqs==[raw] and gate.receipts==int(kind!='cut') and gate.refused==3
                if gate.receipts:
                    assert json.loads((out/'1.receipt').read_text())['response_sha256']==digest(wire)
                assert gate.state==('terminal' if kind=='clean' else 'failed')
                print(json.dumps(dict(case=kind,attempts=gate.attempts,received=len(reqs),receipts=gate.receipts,state=gate.state,first_before_rest=True,wire_equal=kind=='clean' or None,real=0)))
                resp.close()
        finally:await runner.cleanup()

mock_cli.loopback()
for k in ['clean','cut','abandon']:asyncio.run(case(k))
