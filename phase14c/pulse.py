"""SSE comments while the host validates a complete response.

The caller must finish identity, usage, tool, deduplication and durable
receipt checks before calling deliver(). No provider or model is started here.
"""

import json
import os
import time
from threading import Event, Thread
from time import monotonic

from . import transport as tx


def read(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("missing/linked file")
    return json.loads(path.read_bytes())


def append(path, record):
    data = json.dumps(dict(ts=time.time(), **record), sort_keys=True, separators=(",", ":"))
    with path.open("ab") as fp:
        fp.write(data.encode() + b"\n")
        fp.flush()
        os.fsync(fp.fileno())


class Drain:
    def __init__(self, handler, out, idx):
        self.h = handler
        self.out = out
        self.idx = idx
        self.closing = Event()
        self.open = False
        self.lost = False
        self.thread = Thread(target=self.run, daemon=True)
        self.h.connection.settimeout(tx.WRITE_TIMEOUT)
        self.deadline = (
            read(out / "solve-clock.json")["deadline_mono"]
            if (out / "solve-clock.json").is_file()
            else None
        )

    def record(self, event, **more):
        append(
            self.out / "transport.jsonl",
            dict(attempt=self.idx, event=event, mono=monotonic(), **more),
        )

    def vanished(self):
        return (
            self.lost
            or tx.closed(self.out)
            or (self.deadline is not None and monotonic() >= self.deadline)
        )

    def run(self):
        if self.closing.wait(tx.FIRST):
            return
        try:
            while not self.closing.is_set() and not self.vanished():
                if not self.open:
                    self.open = True
                    self.h.send_response(200)
                    self.h.send_header("Content-Type", "text/event-stream")
                    self.h.send_header("Cache-Control", "no-store, no-transform")
                    self.h.send_header("Connection", "close")
                    self.h.end_headers()
                    self.record("headers_sent")
                self.h.wfile.write(b": waiting for validated response\n\n")
                self.h.wfile.flush()
                self.record("heartbeat")
                if self.closing.wait(tx.PULSE):
                    return
        except Exception as exc:
            self.lost = True
            self.record("peer_lost", reason=type(exc).__name__)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.closing.set()
        self.thread.join()

    def fail(self):
        self.h.close_connection = True
        if not self.vanished():
            if self.open:
                self.h.wfile.write(
                    b'event: error\ndata: {"type":"error","error":'
                    b'{"type":"api_error","message":"gateway validation failed"}}\n\n'
                )
                self.h.wfile.flush()
            else:
                self.h.send_error(400)

    def deliver(self, body):
        if self.vanished():
            raise BrokenPipeError("closed session")
        if not self.open:
            self.h.send_response(200)
            self.h.send_header("Content-Type", "text/event-stream")
            self.h.send_header("Content-Length", str(len(body)))
            self.h.end_headers()
        self.record("validated_write", size=len(body))
        if self.vanished():
            raise BrokenPipeError("closed session")
        self.h.wfile.write(body)
        self.h.wfile.flush()
        self.record("validated_flush", size=len(body))
        self.h.close_connection = True
