"""Pinned CLI fixture. Use -IB inside a new, loopback-only network namespace.

mock(case) yields a server with .base (including /api), .token (synthetic),
.rows and .errors. To test a relay, supply exercise(case, binary, route), where
route(server) is a context manager yielding (loopback_base, dummy_client_token).
No production secret, settings, client log or model payload is needed.
"""
import contextlib
import fcntl
import hashlib
import http.server
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'code'))
import direct

HTTP_ERRORS = {
    "400": "invalid_request_error", "404": "not_found_error",
    "429": "rate_limit_error", "500": "api_error", "503": "overloaded_error",
}
CASES = ("ok", "tool", "multi", *HTTP_ERRORS, "404_once", "first_byte",
         "broken_stream", "writeback", "background", "three_tools", "compact", "compact_summary")
BINARY = os.environ.get("CLAUDE_BIN", str(HERE.parent / "bin" / "claude"))
PINNED = "74c5538dddbdbacc701f55ada9b49f5b28790929678fcefe7e2e0c0331e48eb2"


def check_network():
    if [s for _, s in socket.if_nameindex()] != ["lo"]:
        raise RuntimeError("a fresh loopback-only network namespace is required")


def loopback():
    check_network()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as fd:
        # SIOCSIFFLAGS requires CAP_NET_ADMIN inside the new user namespace.
        fcntl.ioctl(fd, 0x8914, struct.pack("16sH22x", b"lo", 1))


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def mcp(path, client_fp, upstream_fp):
    # Record presence and equality only. No environment values or RPCs.
    value = os.getenv("ANTHROPIC_AUTH_TOKEN", "")
    with open(path, "a", encoding="utf-8") as audit:
        print(json.dumps(dict(token_present=bool(value), client_match=fingerprint(value) == client_fp,
                              upstream_match=fingerprint(value) == upstream_fp)),
              file=audit, flush=True)
        for line in sys.stdin:
            req = json.loads(line)
            if "id" not in req:
                continue
            method = req["method"]
            result = {}
            if method == "initialize":
                result = dict(protocolVersion=req["params"]["protocolVersion"],
                              capabilities=dict(tools={}),
                              serverInfo=dict(name="eda", version="1"))
            elif method == "tools/list":
                result = dict(tools=[dict(name="run", description="fixture",
                    inputSchema=dict(type="object", properties=dict(command=dict(type="string")),
                                     required=["command"]))])
            elif method == "tools/call":
                command = req["params"]["arguments"]["command"]
                code = 7 if command == "fail" else 0
                print(json.dumps(dict(called=True, rc=code)), file=audit, flush=True)
                if command == "idle":
                    time.sleep(2)
                content = json.dumps(dict(exit=code, stdout="", stderr=""))
                result = dict(content=[dict(type="text", text=content)])
            print(json.dumps(dict(jsonrpc="2.0", id=req["id"], result=result)), flush=True)


def response(n, commands, large=False, text="fixture"):
    usage = dict(input_tokens=1_100_000 if large else 7, output_tokens=1,
                 cache_read_input_tokens=0, cache_creation_input_tokens=0)
    msg = dict(role="assistant", model=direct.MODEL, id=f"msg_offline_{n}",
               type="message", content=[], usage=usage, stop_reason=None, stop_sequence=None)
    events = [dict(type="message_start", message=msg.copy())]
    blocks = msg["content"] = []

    def block(initial, complete, *deltas):
        i = len(blocks)
        events.append(dict(type="content_block_start", index=i, content_block=initial))
        events.extend(dict(type="content_block_delta", index=i, delta=d) for d in deltas)
        events.append(dict(type="content_block_stop", index=i))
        blocks.append(dict(initial, **complete))

    block(dict(type="thinking", thinking=""), dict(signature="offline"),
          dict(type="thinking_delta", thinking="", estimated_tokens=None),
          dict(type="signature_delta", signature="offline"))
    for i, command in enumerate(commands):
        data = dict(command=command)
        block(dict(type="tool_use", id=f"toolu_{n}_{i}", name=direct.TOOL, input={}),
              dict(input=data), dict(type="input_json_delta", partial_json=json.dumps(data)))
    if not commands:
        block(dict(type="text", text=""), dict(text=text),
              dict(type="text_delta", text=text))
    msg["stop_reason"] = "tool_use" if commands else "end_turn"
    msg["usage"] = dict(usage, output_tokens=12)
    events.extend([dict(type="message_delta", delta=dict(stop_reason=msg["stop_reason"],
                       stop_sequence=None), usage=dict(output_tokens=12)),
                   dict(type="message_stop")])
    frames = [("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e))).encode() for e in events]
    return msg, frames


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        srv = self.server
        endpoint = self.path.partition("?")[0]
        kind = {"/api/v1/messages": "messages", "/api/v1/messages/count_tokens":
                "count_tokens"}.get(endpoint, "other")
        row = dict(kind=kind, ms=round(1000 * (time.monotonic() - srv.start)),
                   before_prompt=not srv.prompt_sent, status=None)
        with srv.lock:
            srv.rows.append(row)
            n = sum(r["kind"] == "messages" for r in srv.rows)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        obj = json.loads(body or b"{}")
        messages = obj.get("messages", [])
        last = messages[-1].get("content", []) if messages else []
        results = [b.get("tool_use_id") for b in last if isinstance(b, dict)
                   and b.get("type") == "tool_result"]
        row.update(stream=obj.get("stream", False) is True,
                   auth_ok=self.headers.get("Authorization") == "Bearer " + srv.token,
                   model_ok=obj.get("model") == direct.MODEL,
                   effort_ok=obj.get("output_config", {}).get("effort") == "high",
                   limit_ok=obj.get("max_tokens") == 32768,
                   tools_ok=[t.get("name") for t in obj.get("tools", [])] == [direct.TOOL],
                   n_messages=len(messages), tool_results=len(results))
        if kind == "count_tokens":
            return self.reply(row, 200, dict(input_tokens=7))
        if kind != "messages" or n > 12:
            return self.reply(row, 400, dict(type="error", error=dict(
                type="invalid_request_error", message="fixture")))
        with srv.lock:
            if n == 1:
                srv.first_body = body
                srv.first_messages = messages
            elif hasattr(srv, "first_body"):
                row.update(same_messages=messages == srv.first_messages, same_body=body == srv.first_body)
            if srv.case in ("compact", "compact_summary", "three_tools"):
                row["summary_marker"] = "summary" in json.dumps(last).lower()
                row["same_as_previous"] = messages == getattr(srv, "previous", None)
                row["results_from"] = [i for i in range(1, 4) if f"toolu_{i}_0" in results]
                srv.previous = messages
        if srv.expected_ids and not row.get("summary_marker"):
            row["matched_results"] = sorted(results) == sorted(srv.expected_ids)
        case = srv.case
        if case == "404_once":
            case = "404" if n == 1 else "ok"
        if case in HTTP_ERRORS:
            return self.reply(row, int(case), dict(type="error", error=dict(
                type=HTTP_ERRORS[case], message="fixture")))
        if case == "first_byte":
            row["no_headers"] = True
            self.connection.settimeout(5)
            try:
                row["client_closed"] = not self.connection.recv(1)
            except ConnectionResetError:
                row["client_closed"] = True
            except TimeoutError:
                row["client_closed"] = False
            row["wait_ms"] = round(1000 * (time.monotonic() - srv.start)) - row["ms"]
            return
        schedule = {"tool": [["ok"]], "multi": [["ok"], ["left", "right"], ["fail"]],
                    "background": [["idle"]], "compact": [["ok"], ["ok"], ["ok"]]}
        plan = schedule.get("compact" if case in ("three_tools", "compact_summary") else case, [])
        commands = plan[n - 1] if n <= len(plan) else []
        # Exceed the stdout pipe capacity so that the final CLI record cannot
        # also have been written when the consumer cuts the preceding record.
        answer = "x" * 65536 if case == "writeback" else "fixture"
        if case == "compact_summary" and row.get("summary_marker"):
            answer = "<summary>Offline fixture summary.</summary>"
        msg, frames = response(n, commands, large=case.startswith("compact") and n == 3, text=answer)
        if not row.get("summary_marker"):
            srv.expected_ids = [b["id"] for b in msg["content"] if b["type"] == "tool_use"]
        if not row["stream"]:
            return self.reply(row, 200, msg)
        data = b"".join(frames)
        partial = case == "broken_stream"
        self.headers_for(row, 200, "text/event-stream", len(data))
        if partial:
            row["partial"] = True
            data = b"".join(frames[:3]) + frames[3][:10]
        self.wfile.write(data)
        self.wfile.flush()
        row["body_sent"] = not partial
        if partial:
            self.connection.shutdown(socket.SHUT_WR)

    def headers_for(self, row, status, content_type, size):
        row["status"] = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("request-id", "req_offline")
        self.end_headers()

    def reply(self, row, status, content):
        data = json.dumps(content).encode()
        self.headers_for(row, status, "application/json", len(data))
        self.wfile.write(data)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = False

    def handle_error(self, request, client_address):
        self.errors.append(sys.exc_info()[0].__name__)


@contextlib.contextmanager
def mock(case):
    check_network()
    if case not in CASES:
        raise ValueError("unsupported fixture case")
    with Server(("127.0.0.1", 0), Handler) as server:
        server.case = case
        server.token = secrets.token_hex(16)
        server.base = "http://127.0.0.1:%d/api" % server.server_port
        server.rows = []
        server.errors = []
        server.lock = threading.Lock()
        server.expected_ids = []
        server.prompt_sent = False
        server.start = time.monotonic()
        worker = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def clean_env(td):
    return dict(PATH="/usr/bin:/bin", HOME=td, TMPDIR=td, LANG="C.UTF-8")


def verify(binary):
    check_network()
    digest = hashlib.sha256()
    with open(binary, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != PINNED:
        raise RuntimeError("client binary mismatch")
    with tempfile.TemporaryDirectory(dir=HERE) as td:
        v = subprocess.run([binary, "--version"], cwd=td, env=clean_env(td),
                           capture_output=True, timeout=10)
        if v.returncode or v.stdout.split()[:1] != [b"2.1.355"]:
            raise RuntimeError("pinned client mismatch")
        return dict(version="2.1.355", sha256=digest.hexdigest())


def interrupt_writeback(child):
    """Close the real downstream pipe after the CLI parsed the synthetic answer."""
    state = dict(answer_parsed=False, pipe_closed=False)
    out = bytearray()
    err = bytearray()

    def receive():
        for line in child.stdout:
            out.extend(line)
            if not line.startswith(b"{"):
                continue
            event = json.loads(line)
            message = event.get("message", {})
            if event.get("type") == "assistant" and any(
                b.get("type") == "text" and b.get("text") == "x" * 65536
                for b in message.get("content", [])
            ):
                state["answer_parsed"] = True
                child.stdout.close()
                state["pipe_closed"] = True
                return

    fcntl.fcntl(child.stdout.fileno(), fcntl.F_SETPIPE_SZ, 4096)
    reader = threading.Thread(target=receive)
    drain = threading.Thread(target=lambda: err.extend(child.stderr.read()))
    reader.start()
    drain.start()
    child.stdin.write(b"fixture")
    child.stdin.close()
    expired = False
    try:
        child.wait(timeout=30)
    except subprocess.TimeoutExpired:
        expired = True
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
    reader.join()
    drain.join()
    child.stderr.close()
    child.stdout.close()
    return bytes(out), bytes(err), expired, state


def exercise(case, binary=BINARY, route=None):
    with tempfile.TemporaryDirectory(dir=HERE) as td, mock(case) as server:
        manager = route(server) if route else contextlib.nullcontext((server.base, server.token))
        with manager as (base, token):
            parsed = urlsplit(base)
            if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
                raise RuntimeError("test route must target loopback")
            audit = Path(td, "audit")
            env = clean_env(td)
            env.update(direct.configure(base, token))
            if case == "first_byte":
                env["API_TIMEOUT_MS"] = "350"
            config = dict(mcpServers=dict(eda=dict(command=sys.executable,
                        args=["-IB", str(Path(__file__).resolve()), "--mcp", str(audit),
                              fingerprint(token), fingerprint(server.token)])))
            argv = direct.cmd(binary, json.dumps(config))
            child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=env, cwd=td, start_new_session=True)
            expired = False
            if case == "background":
                time.sleep(2)
            server.prompt_sent = True
            cut = None
            if case == "writeback":
                out, err, expired, cut = interrupt_writeback(child)
            else:
                try:
                    out, err = child.communicate(b"fixture", timeout=30)
                except subprocess.TimeoutExpired:
                    expired = True
                    os.killpg(child.pid, signal.SIGKILL)
                    out, err = child.communicate()
            rpc = [json.loads(line) for line in audit.read_text().splitlines()] if audit.exists() else []
            events = [json.loads(line) for line in out.splitlines() if line.startswith(b"{")]
        posts = [r for r in server.rows if r["kind"] == "messages"]
        return dict(case=case, rc=child.returncode, expired=expired, rpc=rpc, posts=server.rows,
                    inference_posts=len(posts), errors=server.errors, cli_events=len(events), cut=cut,
                    result_seen=any(e.get("type") == "result" for e in events),
                    compact_boundary=sum(e.get("subtype") == "compact_boundary" for e in events),
                    success=any(e.get("type")=="result" and not e.get("is_error") for e in events),
                    token_echo=any(x.encode() in out + err for x in [token, server.token] if len(x) >= 12))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--mcp"]:
        mcp(*sys.argv[2:])
    else:
        loopback()
        print(json.dumps(verify(BINARY)), flush=True)
        for case in sys.argv[1:] or CASES:
            print(json.dumps(exercise(case)), flush=True)
