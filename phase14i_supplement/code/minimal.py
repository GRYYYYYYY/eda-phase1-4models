"""One trial, one authenticated Messages sender. No replay or resumption.

The client connects on the trial's isolated loopback. Only the trusted host knows
the upstream bearer. The supplied launcher only constructs loopback fixtures.
"""
import asyncio, hashlib, json, os, secrets, time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from direct import MODEL, TOOL

TARGET = "https://router.shengsuanyun.com/api"
COUNTERS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
HOP = {"connection","keep-alive","proxy-authenticate","proxy-authorization","te","trailer","transfer-encoding","upgrade","content-length","host","authorization","x-api-key","cookie","accept-encoding"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def commit(path, fields):
    with path.open("xb") as f:
        f.write(json.dumps(dict(fields, at=time.time(), mono=time.monotonic()), allow_nan=False).encode())
        f.flush()
        os.fsync(f.fileno())
    fd=os.open(path.parent,os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


class Meter:
    """Tap complete event lines for settlement only. Never serialize client content."""
    def __init__(self):
        self.buf=b""
        self.usage={}
        self.model_ok=False
        self.message=None
        self.stop=None
        self.complete=False
        self.tools=[]
        self.raw=hashlib.sha256()
        self.size=0
        self.invalid=False

    def feed(self,data):
        self.size+=len(data)
        self.raw.update(data)
        lines=(self.buf+data).split(b"\n")
        self.buf=lines.pop()
        for line in lines:
            if not line.startswith(b"data:") or line[5:].strip()==b"[DONE]":
                continue
            try:
                evt=json.loads(line[5:])
                kind=evt.get("type")
                if kind=="message_start":
                    msg=evt["message"]
                    self.invalid |= self.message is not None
                    self.model_ok=msg["model"]==MODEL
                    self.message=digest(msg["id"].encode())
                    u=msg["usage"]
                    self.usage={k:u[k] for k in COUNTERS[:3] if k in u}
                elif kind=="content_block_start":
                    block=evt["content_block"]
                    if block.get("type")=="tool_use":
                        self.invalid |= block["name"]!=TOOL
                        self.tools.append(block["id"])
                elif kind=="message_delta":
                    self.stop=evt["delta"].get("stop_reason") or self.stop
                    u=evt.get("usage",{})
                    for k in COUNTERS[:3]:
                        if k in u and k in self.usage and u[k]!=self.usage[k]:
                            self.invalid=True
                    self.usage.update({k:u[k] for k in COUNTERS if k in u})
                elif kind=="message_stop":
                    self.invalid |= self.complete
                    self.complete=True
                elif kind=="error":
                    self.invalid=True
            except (KeyError, ValueError, AttributeError, TypeError):
                self.invalid=True

    def settled(self):
        return bool(not self.invalid and self.model_ok and self.complete and self.message and self.stop
                    and all(type(self.usage.get(k)) is int and self.usage[k]>=0 for k in COUNTERS)
                    and (self.stop=="tool_use")==bool(self.tools) and len(set(self.tools))==len(self.tools))


def matches_turn(body, expected, prompt):
    """Bind a new turn to the immediately outstanding tool results, not global body equality."""
    data=json.loads(body)
    if (data.get("model")!=MODEL or data.get("stream") is not True or
        data.get("max_tokens")!=32768 or data.get("output_config",{}).get("effort")!="high"
        or [x["name"] for x in data.get("tools",[])]!=[TOOL]):
        return False
    messages=data["messages"]
    if expected is None:
        first=messages[0]
        content=first["content"]
        if isinstance(content,list):
            content=content[0]["text"]
        return (first["role"]=="user" and (prompt is None or digest(content.encode())==prompt)
                and all(m["role"]=="system" for m in messages[1:]))
    last=messages[-1]
    ids=[v["tool_use_id"] for v in last["content"] if v.get("type")=="tool_result"]
    return last["role"]=="user" and bool(expected) and sorted(ids)==sorted(expected)


class Relay:
    def __init__(self, directory, upstream, bearer, deadline, prompt, *, permit, observe=None):
        u=urlsplit(upstream)
        if upstream!=TARGET and not (u.scheme=="http" and u.hostname=="127.0.0.1" and u.port and u.path=="/api" and not u.username and not u.query and not u.fragment):
            raise ValueError("endpoint")
        self.directory=Path(directory)
        self.upstream=upstream
        self.bearer=bearer
        self.local=secrets.token_hex(24)
        self.prompt=prompt
        self.permit=permit
        self.observe=observe
        self.deadline=deadline
        self.state="fresh"
        self.started=0
        self.receipts=0
        self.attempts=0
        self.refused=0
        self.expected=None
        self.returned=0
        self.busy=False
        self.done=asyncio.Event()
        self.done.set()
        self.raw_status=None

    def active(self):
        return time.monotonic()<self.deadline and self.state not in ("closed","failed","terminal") and self.permit()

    def note(self,**fields):
        if self.observe:
            try:self.observe(**fields)
            except Exception:pass

    async def __aenter__(self):
        self.directory.mkdir(mode=0o700,exist_ok=False)
        commit(self.directory/"claim",{"mode":"MINIMAL_RELAY","deadline":self.deadline})
        app=web.Application(client_max_size=0)
        app.router.add_post("/api/v1/messages",self.post)
        self.runner=web.AppRunner(app,access_log=None,shutdown_timeout=1)
        await self.runner.setup()
        self.site=web.TCPSite(self.runner,"127.0.0.1",0)
        await self.site.start()
        self.base="http://127.0.0.1:%d/api"%self.runner.addresses[0][1]
        return self

    async def __aexit__(self,*exc):
        self.end_state=self.state
        self.state="closed"
        self.done.set()
        await self.runner.cleanup()
        self.bearer=None

    async def claim_tool(self):
        await self.done.wait()
        if not self.active() or self.state!="tools" or self.busy or self.returned>=len(self.expected):
            raise RuntimeError("tool without grant")
        self.busy=True

    def tool_delivered(self):
        if self.state!="tools" or not self.busy:
            raise RuntimeError("tool state")
        self.returned+=1
        self.busy=False

    def deny(self):
        self.refused+=1
        return web.json_response({"type":"error","error":{"type":"invalid_request_error","message":"turn closed"}},status=400)

    async def post(self,req):
        self.attempts+=1
        if req.headers.get("Authorization")!="Bearer "+self.local:
            return self.deny()
        try:
            async with asyncio.timeout_at(self.deadline):
                raw=await req.read()
            if (not self.active() or self.state not in ("fresh","tools") or self.busy
                or self.returned!=len(self.expected or []) or not matches_turn(raw,self.expected,self.prompt)):
                return self.deny()
        except (ValueError,TypeError,IndexError,AttributeError,KeyError,TimeoutError,ConnectionError):
            return self.deny()
        # No await between consuming this grant and recording the intent.
        self.state="sending"
        self.done.clear()
        self.started+=1
        seq=self.started
        stream=None
        try:
            async with asyncio.timeout_at(self.deadline):
                commit(self.directory/f"{seq}.intent",dict(n=seq,body_sha256=digest(raw),request_bytes=len(raw),model=MODEL))
                if not self.active():
                    raise RuntimeError("admission closed")
                headers={k:v for k,v in req.headers.items() if k.lower() not in HOP}
                headers.update(Authorization="Bearer "+self.bearer)
                headers["Accept-Encoding"]="identity"
                # Single connection and one POST, no redirects or transport retry.
                timeout=aiohttp.ClientTimeout(total=None,sock_connect=30,sock_read=600)
                async with aiohttp.ClientSession(timeout=timeout,trust_env=False,auto_decompress=False) as session:
                    async with session.post(self.upstream[:-4]+req.raw_path,data=raw,headers=headers,allow_redirects=False) as resp:
                        self.raw_status=resp.status
                        if resp.status!=200 or resp.content_type!="text/event-stream" or resp.headers.get("Content-Encoding","identity")!="identity":
                            commit(self.directory/f"{seq}.error",dict(status=resp.status))
                            self.state="failed"
                            return web.json_response({"type":"error","error":{"type":"api_error","message":"upstream unavailable"}},status=resp.status if resp.status>=400 else 502)
                        trace=resp.headers.get("request-id") or resp.headers.get("x-request-id")
                        meter=Meter()
                        stream=web.StreamResponse(headers={"Content-Type":resp.headers["Content-Type"],"Cache-Control":"no-store"})
                        await stream.prepare(req)
                        lost=False
                        async for piece in resp.content.iter_any():
                            if not self.active():
                                raise RuntimeError("arm closed")
                            # No buffering behind the event parser. Continue metering on disconnect.
                            if not lost:
                                try:await stream.write(piece)
                                except (OSError,RuntimeError):lost=True
                            meter.feed(piece)
                        if not meter.settled():
                            raise RuntimeError("unsettled response")
                        commit(self.directory/f"{seq}.receipt",dict(n=seq,status=resp.status,usage=meter.usage,model=MODEL,
                            response_sha256=meter.raw.hexdigest(),response_bytes=meter.size,
                            message_sha256=meter.message,request_id_sha256=digest(trace.encode()) if trace else None,
                            tool_count=len(meter.tools),stop=meter.stop if meter.stop in ("tool_use","end_turn","stop_sequence","max_tokens","refusal") else "other"))
                        self.receipts+=1
                        if lost or req.transport is None or req.transport.is_closing() or not self.active():
                            raise RuntimeError("write interrupted")
                        await stream.write_eof()
                        self.expected=meter.tools
                        self.returned=0
                        self.state="tools" if meter.tools else "terminal"
                        self.note(event="settled",seq=seq)
                        return stream
        except BaseException as err:
            self.state="failed"
            self.note(event="stop",seq=seq,kind=type(err).__name__)
            if isinstance(err,asyncio.CancelledError):raise
            if stream is not None:
                if req.transport:req.transport.close()
                return stream
            return web.Response(status=502)
        finally:
            self.done.set()
