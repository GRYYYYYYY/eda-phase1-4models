"""Same native client with the same server faults. Never use a public address."""
import os,sys,contextlib,json,socket,time,asyncio,tempfile,threading
from pathlib import Path
F=Path(__file__).resolve().parent
sys.path[:0]=[str(F.parent/'code'),str(F)]
from minimal import Relay,digest
import mock_cli

def exercise(case):
    result={}
    @contextlib.contextmanager
    def route(server):
        started=threading.Event()
        stopped=threading.Event()
        with tempfile.TemporaryDirectory() as scratch:
            gate=Relay(Path(scratch)/"ledger",server.base,server.token,time.monotonic()+35,digest(b"fixture"),permit=lambda:True)
            async def run():
                async with gate:
                    started.set()
                    await asyncio.to_thread(stopped.wait)
            thread=threading.Thread(target=lambda: asyncio.run(run()),daemon=True)
            thread.start()
            try:
                assert started.wait(10)
                yield gate.base,gate.local
            finally:
                stopped.set()
                thread.join(10)
                assert not thread.is_alive()
            result.update(client_attempts=gate.attempts,refused=gate.refused,intents=gate.started,receipts=gate.receipts,state=gate.end_state)
            assert gate.started==len(list(gate.directory.glob('*.intent')))
            assert gate.receipts==len(list(gate.directory.glob('*.receipt')))
            try:
                asyncio.run(gate.__aenter__())
            except FileExistsError:result['reopen_denied']=True
            else:raise AssertionError
    data=mock_cli.exercise(case,binary=mock_cli.BINARY,route=route)
    result.update(data)
    return result

if __name__=='__main__':
    mock_cli.loopback()
    mock_cli.verify(mock_cli.BINARY)
    for case in ['ok','400','404','404_once','429','500','503','first_byte','broken_stream','writeback']:
        data=exercise(case)
        print(json.dumps(data),flush=True)
        assert data['inference_posts']==data['intents']==1 and not data['expired']
        assert not data['token_echo'] and data['posts'][0]['auth_ok']
        assert not any(r.get('upstream_match') for r in data['rpc'])
        assert data['receipts']==int(case in ('ok','writeback'))
        if case=='404_once':assert data['refused']>=1 and not data['success']
