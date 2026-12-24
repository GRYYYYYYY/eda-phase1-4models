"""One-shot, no-auth SSY metadata service. No arbitrary URLs, headers or bodies."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import time

HOST = "router.shengsuanyun.com"
TARGETS = ("anthropic/claude-opus-5.5", "anthropic/claude-fable-5.2")
POLICY = {b"CATALOG": "/api/v1/models", b"NOAUTH": "/api/v1/balance"}


def request(op, ctx):
    c = http.client.HTTPSConnection(HOST, timeout=12, context=ctx)
    try:
        c.connect()
        tls = c.sock.version()
        c.request("GET", POLICY[op], headers={"Accept": "application/json"})
        r = c.getresponse()
        reply = dict(tls=tls, status=r.status)
        if r.headers.get_content_type() != "application/json":
            raise ValueError("content type")
        if op == b"CATALOG" and r.status == 200:
            raw = r.read(4000001)
            if len(raw) > 4000000:
                raise ValueError("size")
            items = json.loads(raw)["data"]
            reply["ids"] = [t for t in TARGETS if any(i.get("id") == t for i in items)]
            reply["digest"] = hashlib.sha256(raw).hexdigest()
        return reply
    finally:
        c.close()


def process(conn, ctx):
    spent = set()
    with conn.makefile("rb") as src:
        for index in range(6):
            line = src.readline(64)
            if not line:
                break
            op = line[:-1]
            if line == b"END\n":
                break
            if not line.endswith(b"\n"):
                break
            if op not in POLICY:
                response = {"denied": "policy"}
            elif op in spent:
                response = {"denied": "duplicate"}
            else:
                spent.add(op)
                try:
                    response = request(op, ctx)
                except Exception as exc:
                    response = {"error": type(exc).__name__}
            print(
                json.dumps(
                    dict(
                        index=index,
                        ts=time.time(),
                        path=POLICY.get(op),
                        response=response,
                    )
                ),
                flush=True,
            )
            conn.sendall(json.dumps(response, separators=(",", ":")).encode() + b"\n")
    return len(spent)


def main(endpoint, ca, digest):
    if os.getuid() == 0 or hashlib.sha256(Path(ca).read_bytes()).hexdigest() != digest:
        raise RuntimeError("unsafe deployment")
    ctx = ssl.create_default_context(cafile=ca)
    if not ctx.check_hostname or ctx.verify_mode != ssl.CERT_REQUIRED:
        raise RuntimeError("TLS")
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(endpoint)
        try:
            os.chmod(endpoint, 0o600)
            s.listen(1)
            s.settimeout(180)
            with s.accept()[0] as conn:
                conn.settimeout(420)
                count = process(conn, ctx)
                print(
                    json.dumps(
                        dict(metadata_attempts=count, inference_permitted=False)
                    ),
                    flush=True,
                )
        finally:
            os.unlink(endpoint)


if __name__ == "__main__":
    main(*sys.argv[1:])
