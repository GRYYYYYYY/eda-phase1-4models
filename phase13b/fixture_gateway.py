"""Synthetic Messages over a loopback-only network namespace. No upstream transport."""

import fcntl
import hashlib
import http.server
import io
import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

import gate_control
from adapters import IDS
from mock_cli import Fake
from work_checkpoint import atomic, encode


class Gateway(Fake):
    def do_POST(self):
        svc = self.server
        n = len(svc.trace) + 1
        if (
            self.path.split("?")[0] != "/api/v1/messages"
            or n > 2
            or (svc.out / "events" / str(n)).exists()
        ):
            atomic(svc.out / "blocked", b"unexpected post")
            return self.send_error(409)
        size = int(self.headers["Content-Length"])
        assert 0 < size < 3000000
        data = self.rfile.read(size)
        req = json.loads(data)
        assert req["model"] == IDS["CO55"]
        assert b"/solution/" not in data and b"/tests/" not in data and b"6_final.odb" not in data
        if n == 2:
            blocks = [
                b
                for m in req["messages"]
                if isinstance(m.get("content"), list)
                for b in m["content"]
                if isinstance(b, dict)
            ]
            ret = [
                b
                for b in blocks
                if b.get("type") == "tool_result" and b.get("tool_use_id") == "toolu_abc"
            ]
            assert len(ret) == 1 and svc.expected in json.dumps(ret)
        event = {
            "seq": n,
            "request": hashlib.sha256(data).hexdigest(),
            "sent_at": time.time(),
            "route": "loopback",
            "bytes": size,
        }
        assert not (svc.out / "events" / str(n)).exists()
        atomic(svc.out / "events" / str(n), encode(event))
        self.rfile = io.BytesIO(data)
        real = self.wfile
        self.wfile = io.BytesIO()
        super().do_POST()
        wire = self.wfile.getvalue()
        self.wfile = real
        assert b"message_stop" in wire and svc.trace[-1]["exact_prompt"]
        if n == 2 and svc.case == "truncated":
            assert wire.count(b'"end_turn"') == 1
            wire = wire.replace(b'"end_turn"', b'"max_tokens"').replace(
                b'"output_tokens": 4', b'"output_tokens": 32768'
            )
        parsed = [json.loads(x[6:]) for x in wire.splitlines() if x.startswith(b"data: ")]
        assert parsed[-1]["type"] == "message_stop" and parsed[0]["message"]["model"] == IDS["CO55"]
        delta = next(x for x in parsed if x.get("type") == "message_delta")
        stop = delta["delta"]["stop_reason"]
        sh = hashlib.sha256(wire).hexdigest()
        event.update(stop=stop, response=sh, finished_at=time.time(), **svc.trace[-1])
        atomic(svc.out / "events" / f"{n}.receipt", encode(event))
        if stop == "max_tokens":
            # A local non-billable stream. Use the actual packed stop/ack mechanism.
            msg = dict(
                status=200, output_stop=gate_control.validate(dict(reason=stop, seq=n, inflight=0))
            )
            gate_control.receive(svc.out, n, msg)
        self.wfile.write(wire)


if __name__ == "__main__":
    assert __debug__ and [n for _, n in socket.if_nameindex()] == ["lo"]
    assert not any(
        k in os.environ
        for k in ("SSY_AUTH_FILE", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        fcntl.ioctl(sk, 0x8914, struct.pack("16sH14x", b"lo", 1))
    out = Path(sys.argv[1])
    case = sys.argv[2]
    assert case in ("normal", "truncated")
    srv = http.server.HTTPServer(("127.0.0.1", 14455), Gateway)
    srv.trace = []
    srv.out = out
    srv.case = case
    srv.command = "set -eu; test $(id -u) = 2000; test ! -r /var/run/docker.sock; test ! -r /solution; test ! -x /solution; test ! -r /tests; test ! -x /tests; printf 'phase-ok' >out/drill.txt; cat out/drill.txt"
    srv.expected = "phase-ok"
    if case == "truncated":
        srv.command = "printf 'error-probe' >out/negative.txt; cat out/negative.txt; echo 'ERROR: fixture' >&2; exit 23"
        srv.expected = "error-probe"
    srv.reply = "Fixture finished. No design submitted."
    (out / "events").mkdir(mode=0o700)
    atomic(
        out / "listener",
        encode(
            dict(
                pid=os.getpid(),
                interfaces=[s for i, s in socket.if_nameindex()],
                address="127.0.0.1",
                upstream=None,
            )
        ),
    )
    srv.serve_forever()
