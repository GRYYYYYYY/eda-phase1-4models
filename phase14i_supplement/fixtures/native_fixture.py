"""No real upstream or credential. Only the pinned CLI sees the original GCD instruction."""
import contextlib, hashlib, json, os, socket, threading, time, secrets
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import direct, mock_cli
from minimal import commit,digest
from supp_agent import NativeAgent, read, ARM

COMPARE="printf 'normal-out'; printf 'normal-err' >&2; exit 7"
LATE="""/usr/bin/python3 -ISB -c 'import os,time
if os.fork(): os._exit(0)
time.sleep(3.25)
with open("sync-result","a") as f: f.write("once")
print("late-stdout", flush=True)'"""
BG="""for n in async-result; do ( /usr/bin/python3 -ISB -c 'import time; time.sleep(8.6);open("async-result","a").write("once")' >async.log 2>&1 & ); done; sleep .15; printf 'entry'"""
TIMEOUT="""/usr/bin/python3 -ISB -c 'import os,time
if os.fork(): os._exit(0)
os.setsid()
time.sleep(7)
open("escaped","w").write("error")'"""
TAIL="""for n in {1..45}; do test -f async-result && break; sleep .10; done
test ! -f escaped && test "$(cat async-result)" = once && test "$(cat sync-result)" = once && printf "checks-ok" """
PLAN=[[COMPARE],["printf 'left'", "printf 'right'"],["/usr/bin/python3 -ISB -c 'print(\"x\"*62000)'"],[LATE],["cat sync-result"],[BG],[TIMEOUT],[TAIL]]
EXPIRE=[["sleep 50; printf overrun > past-deadline"]]


class Mock(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        svc=self.server
        n=len(svc.rows)+1
        assert self.path.split('?')[0]=='/api/v1/messages'
        raw=self.rfile.read(int(self.headers["Content-Length"]))
        row=dict(n=n,hash=digest(raw),mono=time.monotonic(),auth=self.headers.get('Authorization')=='Bearer '+svc.token)
        svc.rows.append(row)
        data=json.loads(raw)
        assert row['auth'] and data['model']==direct.MODEL and data['output_config']['effort']=='high'
        assert data['max_tokens']==32768 and data['stream'] and [t['name'] for t in data['tools']]==[direct.TOOL]
        assert n<=len(svc.plan)+1
        if n>1:
            content=data['messages'][-1]['content']
            results=[x for x in content if x.get('type')=='tool_result']
            assert len(results)==len(svc.ids) and [x['tool_use_id'] for x in results]==svc.ids
            for result in results:
                txt=result["content"]
                if isinstance(txt,list):txt=txt[0]['text']
                got=json.loads(txt)
                svc.results.append(got)
            row["returned"]=len(results)
        commands=svc.plan[n-1] if n<=len(svc.plan) else []
        msg,frames=mock_cli.response(n,commands)
        svc.ids=[b["id"] for b in msg['content'] if b['type']=='tool_use']
        row["tools"]=len(svc.ids)
        wire=b"".join(frames)
        row["response"]=digest(wire)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(wire)))
        self.send_header("request-id",f"synthetic-{n}")
        self.end_headers()
        self.wfile.write(frames[0])
        self.wfile.flush()
        time.sleep(.03)
        self.wfile.write(b''.join(frames[1:]))


class OfflineAgent(NativeAgent):
    def __init__(self,*args,case,**kw):
        super().__init__(*args,**kw)
        assert case in ("normal","expire","preview")
        self.case=case
        self.arm_limit=25 if case=='expire' else ARM
        self.tool_limit=5400 if case=='expire' else 5.6
        self.drops=0
        self.permit=lambda:socket.if_nameindex()==[(1,"lo")] and os.environ.get("SUP_OFFLINE")=="1"

    async def setup(self,environment):
        assert self.permit() and not any(k.startswith(('ANTHROPIC','SSY_')) for k in os.environ)
        await super().setup(environment)
        if self.case=='normal':
            raw=await environment.exec(command=COMPARE,cwd="/app",user="ic_atlas",timeout_sec=15)
            assert raw.return_code==7
            # Harbor 0.21.0 merges stderr into stdout.
            assert (raw.stdout or '')+(raw.stderr or '')=='normal-outnormal-err'
            commit(self.out/'official-exec.json',dict(exit=raw.return_code,merged=not raw.stderr,
                digest=digest(((raw.stdout or '')+(raw.stderr or '')).encode())))

    def diagnostic(self,**v):
        self.drops+=1
        raise OSError("injected telemetry unavailable")

    @contextlib.contextmanager
    def upstream(self):
        assert self.permit()
        with ThreadingHTTPServer(("127.0.0.1",0),Mock) as server:
            server.plan={"normal":PLAN,"expire":EXPIRE,"preview":[PLAN[2]]}[self.case]
            server.token=secrets.token_hex(32)
            server.rows=[];server.ids=[];server.results=[]
            worker=threading.Thread(target=server.serve_forever,args=(.03,),daemon=True)
            worker.start()
            try:
                yield "http://127.0.0.1:%d/api"%server.server_port,server.token
            finally:
                server.shutdown();worker.join()
                results=server.results
                checks={}
                if self.case=="normal" and len(results)==9:
                    q=results
                    checks=dict(
                        foreground=(q[0]["exit"]==7 and q[0]["status"]=="nonzero" and q[0]["stdout"]=="normal-out" and q[0]["stderr"]=="normal-err"),
                        double=[t["stdout"] for t in q[1:3]]==["left","right"],
                        preview=q[3].get("stdout_truncated")==True and q[3]["stdout"].startswith("[preview:") and q[3]["stdout"].endswith("x"*100+"\n"),
                        sync=q[4]["stdout"]=="late-stdout\n" and q[4]["descendant_exits"]==[0] and q[4]["cleanup_verified"] and q[5]["stdout"]=="once",
                        background=(q[6]["status"]=="unknown" and q[6]["exit"]==0 and q[6]["released"]==1 and q[6]["stdout"]=="entry"),
                        timeout=q[7]["status"]=="timeout" and q[7]["cleanup_verified"],
                        continued=q[8]["stdout"]=="checks-ok" and q[8]["exit"]==0)
                if self.case=="preview" and len(results)==1:
                    got=results[0]
                    checks=dict(preview=got.get('stdout_truncated') is True and
                        got['stdout']=='[preview: last 7999 of 62001 characters]\n'+'x'*7998+'\n' and
                        got['stderr']=='' and got['exit']==0 and got['status']=='ok')
                    commit(self.out/'preview.json',dict(delivered=digest(json.dumps(got,ensure_ascii=False,allow_nan=False).encode()),
                        length=len(got['stdout']),newline=got['stdout'].endswith('\n')))
                commit(self.out/"observed.json",dict(rows=server.rows,returned=len(results),telemetry_faults=self.drops,checks=checks,real=0))
