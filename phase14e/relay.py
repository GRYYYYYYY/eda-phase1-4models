"""Inside client sandbox. One stdio MCP tool, no shell or credentials required."""

import asyncio
import hashlib
import json
import math
import os
import stat
import sys
import time

PROGRESS_INTERVAL = 30.0
TRACE_PATH = "/run/eda-progress.jsonl"
RESULT_LIMIT = 2_000_000

TOOL = {
    "name": "run",
    "description": "Run a bash command in /app of the current offline solve container. Use this for all file reads, writes and tool executions. Returns stdout, stderr and exit status.",
    "inputSchema": {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
        "additionalProperties": False,
    },
}


def reply(req):
    m = req["method"]
    p = req.get("params", {})
    if m == "initialize":
        return dict(
            protocolVersion=p["protocolVersion"],
            capabilities={"tools": {}},
            serverInfo={"name": "eda", "version": "1"},
        )
    if m == "tools/list":
        return {"tools": [TOOL]}
    if m == "tools/call" and p["name"] == "run":
        return asyncio.run(invoke(p))
    if m == "resources/list":
        return {"resources": []}
    if m == "resources/templates/list":
        return {"resourceTemplates": []}
    return {}


def emit(**fields):
    print(json.dumps(dict(jsonrpc="2.0", **fields), allow_nan=False), flush=True)


def progress_token(params):
    meta = params.get("_meta")
    if not isinstance(meta, dict) or "progressToken" not in meta:
        return None, "missing"
    value = meta["progressToken"]
    if type(value) in (str, int) or (type(value) is float and math.isfinite(value)):
        return value, "valid"
    return None, "invalid"


class Trace:
    """Optional, host-provisioned diagnostic sink. Never log raw RPC fields."""

    def __init__(self):
        self.fd = None
        try:
            fd = os.open(TRACE_PATH, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                return
            self.key = os.urandom(32)
            self.fd = fd
        except OSError:
            pass

    def record(self, call, event, **details):
        if self.fd is None:
            return
        token = call.token
        tag = None
        if token is not None:
            # A fresh per-process key prevents dictionary lookup of small integer tokens.
            tag = hashlib.blake2s(json.dumps(token).encode(), key=self.key, digest_size=12).hexdigest()
        row = dict(mono_ns=time.monotonic_ns(), call=call.seq, event=event,
                   token_type=type(token).__name__, token_tag=tag, **details)
        try:
            os.write(self.fd, (json.dumps(row) + "\n").encode())
        except OSError:
            self.close()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


async def connect():
    return await asyncio.open_unix_connection("/run/eda.sock", limit=RESULT_LIMIT)


async def invoke(params, call=None):
    payload = json.dumps(params["arguments"]).encode() + b"\n"
    reader, writer = await connect()
    try:
        writer.write(payload)
        if call is not None:
            call.sent = True
        await writer.drain()
        if call is not None and not call.cancelled:
            call.start_wait()
        result = await reader.readline()
        if result and (not result.endswith(b"\n") or len(result) > RESULT_LIMIT):
            raise ValueError("incomplete host result")
        return {
            "content": [dict(type="text", text=result.decode().strip())],
            "isError": not result,
        }
    finally:
        writer.close()


class Call:
    """One host transaction. The event loop serializes cancel, tick and response."""

    def __init__(self, seq, request, trace):
        self.seq = seq
        self.id = request["id"]
        self.params = request["params"]
        self.token, token_state = progress_token(self.params)
        self.trace = trace
        self.sent = self.cancelled = False
        self.timer = None
        trace.record(self, "received", token_state=token_state)

    def start_wait(self):
        self.start = time.monotonic()
        self.trace.record(self, "waiting")
        if self.token is not None:
            self.timer = asyncio.get_running_loop().call_later(PROGRESS_INTERVAL, self.tick)

    def tick(self):
        if self.cancelled:
            return
        # Only measured time waiting for the host, no estimate of solver progress.
        elapsed = time.monotonic() - self.start
        emit(method="notifications/progress",
             params=dict(progressToken=self.token, progress=elapsed))
        self.trace.record(self, "progress", elapsed_s=elapsed)
        self.timer = asyncio.get_running_loop().call_later(PROGRESS_INTERVAL, self.tick)

    def cancel(self):
        self.cancelled = True
        if self.timer:
            self.timer.cancel()
        if not self.sent:
            self.task.cancel()
        # The existing host protocol cannot revoke a submitted command. Keep its
        # slot until the host replies. Discard the reply and never retry it.
        self.trace.record(self, "cancelled", submitted=self.sent)

    async def run(self, serial, active):
        try:
            async with serial:
                result = await invoke(self.params, self)
        except Exception:
            response = dict(error={"code": -32603, "message": "tool unavailable"})
        else:
            response = dict(result=result)
        finally:
            if self.timer:
                self.timer.cancel()
            if active.get(self.id) is self:
                del active[self.id]
        if self.cancelled:
            self.trace.record(self, "discarded")
        else:
            emit(id=self.id, **response)
            self.trace.record(self, "error" if "error" in response else "reply")


async def serve():
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=16 * 1024 * 1024)
    transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    serial = asyncio.Lock()
    active = {}
    trace = Trace()
    seq = 0
    try:
        while line := await reader.readline():
            try:
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    continue
            except ValueError:
                continue
            method = msg.get("method")
            params = msg.get("params", {})
            if "id" not in msg:
                if method == "notifications/cancelled" and isinstance(params, dict):
                    key = params.get("requestId")
                    if type(key) in (str, int) and key in active:
                        active.pop(key).cancel()
                continue
            key = msg["id"]
            if type(key) not in (str, int) or key in active:
                emit(id=None, error={"code": -32600, "message": "invalid request id"})
                continue
            try:
                if method == "tools/call" and params["name"] == "run":
                    seq += 1
                    job = active[key] = Call(seq, msg, trace)
                    job.task = loop.create_task(job.run(serial, active))
                else:
                    emit(id=key, result=reply(msg))
            except Exception:
                emit(id=key, error={"code": -32603, "message": "tool unavailable"})
    finally:
        for job in active.values():
            job.cancel()
            job.task.cancel()
        trace.close()
        transport.close()


if __name__ == "__main__":
    asyncio.run(serve())
