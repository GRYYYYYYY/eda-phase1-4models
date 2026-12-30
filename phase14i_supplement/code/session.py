"""One isolated host CLI, stdio MCP and trial-scoped tool admission."""
import asyncio, contextlib, json, os, tempfile, time
from pathlib import Path
import direct, life
from minimal import Relay, digest, commit

ROOT=Path(__file__).resolve().parent
PREVIEW=8000


def sandbox(sock,base,binroot):
    # Only a local nonce enters the CLI. The MCP adapter starts with an empty environment.
    mcp=dict(mcpServers={"eda":{"command":"/usr/bin/env","args":["-i","PATH=/usr/bin:/bin","LANG=C.UTF-8","/usr/bin/python3","-IB","/stdio_mcp.py"]}})
    cmd=direct.cmd("/claude",json.dumps(mcp))
    argv=[str(binroot/"bwrap"),"--unshare-all","--share-net","--new-session","--die-with-parent",
        "--clearenv","--ro-bind","/usr","/usr","--symlink","usr/lib","lib","--symlink","usr/lib64","lib64",
        "--symlink","usr/bin","bin","--dev","/dev","--proc","/proc","--tmpfs","/tmp","--tmpfs","/home",
        "--dir","/home/client","--tmpfs","/work","--chdir","/work","--setenv","PWD","/work",
        "--setenv","HOME","/home/client","--setenv","PATH","/usr/bin:/bin","--setenv","LANG","C.UTF-8",
        "--ro-bind",str(binroot/"claude"),"/claude","--ro-bind",str(sock),"/run/eda.sock"]
    for name in ("boot.py","direct.py","stdio_mcp.py"):
        argv += ["--ro-bind",str(ROOT/name),"/"+name]
    return argv+["/usr/bin/python3","-IB","/boot.py",base]+cmd


def visible(result):
    # Claude Code can replace long MCP content with a local file reference.
    # Only the preview is shortened. Hash the full streams in the tool record.
    reply=dict(result)
    for key in ("stdout","stderr"):
        v=reply[key]
        if not isinstance(v,str):raise life.Unsafe("tool output")
        def size(n):
            return len(json.dumps(v[len(v)-n:],ensure_ascii=False).encode())-2
        lo,hi=0,min(PREVIEW,len(v))
        while lo<hi:
            mid=(lo+hi+1)//2
            if size(mid)<=PREVIEW:lo=mid
            else:hi=mid-1
        if lo<len(v):
            reply[key]=f"[preview: last {lo} of {len(v)} characters]\n"+v[len(v)-lo:]
            reply[key+"_truncated"]=True
    return reply


class Bridge:
    def __init__(self,gate,tools,stats):
        self.gate=gate
        self.tools=tools
        self.stats=stats
        self.failed=asyncio.get_running_loop().create_future()
        self.handlers=set()
        self.closed=False

    async def call(self,reader,writer):
        task=asyncio.current_task()
        self.handlers.add(task)
        work=None
        try:
            req=json.loads(await reader.readline())
            if set(req)!={"command"} or type(req["command"]) is not str or "\0" in req["command"]:
                raise life.Unsafe("tool shape")
            await self.gate.claim_tool()
            start=time.monotonic()
            if self.closed or start>=self.gate.deadline:raise life.ArmExpired()
            work=asyncio.create_task(self.tools.run(req["command"]))
            while not work.done():
                await asyncio.wait({work},timeout=30)
                if self.closed or time.monotonic()>=self.gate.deadline:raise life.ArmExpired()
                if not work.done():
                    writer.write(f"#{int(time.monotonic()-start)}\n".encode())
                    await writer.drain()
            result=work.result()
            reply=visible(result)
            line=json.dumps(reply,ensure_ascii=False,allow_nan=False).encode()
            if self.closed or time.monotonic()>=self.gate.deadline:raise life.ArmExpired()
            if not self.gate.active():raise life.Unsafe("closed")
            writer.write(line+b"\n")
            await writer.drain()
            self.gate.tool_delivered()
            self.stats.append(dict(start=start,done=time.monotonic(),exit=reply["exit"],status=reply["status"],
               released=result.get("released"),cleanup=result.get("cleanup_verified"),descendant_exits=result.get("descendant_exits"),
               preview=bool(reply.get("stdout_truncated") or reply.get("stderr_truncated")),
               stdout=digest(result["stdout"].encode()),stderr=digest(result["stderr"].encode()),response=digest(line)))
        except (Exception,asyncio.CancelledError) as exc:
            self.gate.state="failed"
            if not self.closed and not self.failed.done():
                self.failed.set_result(exc if isinstance(exc,(life.ArmExpired,life.Unsafe)) else life.Unsafe("tool bridge"))
        finally:
            if work and not work.done():
                work.cancel()
                await asyncio.gather(work,return_exceptions=True)
            self.handlers.discard(task)
            writer.close()

    async def stop(self):
        self.closed=True
        for f in tuple(self.handlers):f.cancel()
        if self.handlers:await asyncio.gather(*self.handlers,return_exceptions=True)


async def client(gate,tools,prompt,binroot,stats):
    b=Bridge(gate,tools,stats["tools"])
    with tempfile.TemporaryDirectory(dir="/tmp",prefix="is-") as root:
        sock=Path(root)/"m"
        server=await asyncio.start_unix_server(b.call,path=sock,limit=4*1024*1024)
        async with server:
            p=await asyncio.create_subprocess_exec(*sandbox(sock,gate.base,binroot),
                cwd=root,env={"PATH":"/usr/bin:/bin"},stdin=-1,stdout=-1,stderr=asyncio.subprocess.DEVNULL,
                limit=16*1024*1024)
            async def read_client():
                p.stdin.write(gate.local.encode()+prompt)
                await p.stdin.drain()
                p.stdin.close()
                async for line in p.stdout:
                    x=json.loads(line)
                    event=x.get("type")
                    stats["cli_events"]+=1
                    if event=="system" and x.get("subtype")=="init":
                        if x.get("tools")!=[direct.TOOL] or x.get("model") not in (direct.MODEL,"claude-opus-5-5"):
                            raise RuntimeError("client init")
                        stats["init_ok"]=True
                    if event=="result":
                        stats["cli_result"]=x.get("subtype")=="success" and not x.get("is_error")
                        stats["cli_usage"]={k:v for k,v in (x.get("usage") or {}).items() if type(v) is int}
                rc=await p.wait()
                stats["client_exit"]=rc
                if rc or not stats.get("init_ok") or not stats.get("cli_result"):
                    raise RuntimeError("client incomplete")
                await gate.done.wait()
                if gate.state!="terminal" or gate.receipts!=gate.started or gate.busy:
                    raise RuntimeError("response unconfirmed")
            read=asyncio.create_task(read_client())
            try:
                done,_=await asyncio.wait({read,b.failed},return_when=asyncio.FIRST_COMPLETED)
                if b.failed in done:raise b.failed.result()
                await read
            finally:
                server.close()
                if p.returncode is None:
                    with contextlib.suppress(ProcessLookupError):p.kill()
                await b.stop()
                if not read.done():read.cancel()
                await asyncio.gather(read,return_exceptions=True)
                await p.wait()


async def session(out,base,bearer,prompt,binroot,tools,deadline,permit,observe=None):
    stats=dict(mode="MINIMAL_RELAY",tools=[],cli_events=0,init_ok=False,cli_result=False)
    relay=Relay(out/"meter",base,bearer,deadline,digest(prompt),permit=permit,observe=observe)
    async with relay:
        try:
            async with asyncio.timeout_at(deadline):
                await client(relay,tools,prompt,binroot,stats)
            stats["end"]="complete"
        except (asyncio.CancelledError,life.ArmExpired,TimeoutError) as exc:
            stats["end"]="deadline" if time.monotonic()>=deadline else "cancelled"
            if isinstance(exc,life.ArmExpired):raise asyncio.TimeoutError("arm deadline") from None
            raise
        except Exception as exc:
            stats["end"]="failed"
            stats["error_class"]=type(exc).__name__
            raise
        finally:
            stats.update(attempts=relay.attempts,intents=relay.started,receipts=relay.receipts,
                refused=relay.refused,ended=time.monotonic(),state=relay.state)
            commit(out/"session.json",stats)
    return stats
