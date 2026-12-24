"""Network namespace with loopback only. Real CLI, local scripted protocol, dummy auth, no benchmark."""

import os, asyncio, tempfile, shutil, json
from pathlib import Path
from adapters import Bridge, IDS, ROOT, claude, codex, offline_run, sandbox, sha
from relay import TOOL
import http.server, threading, socket, fcntl, struct, sys

PROMPT = b"Use eda run to copy input to output.\n"


def init():
    if not os.environ.get("P1_LOOPBACK"):
        os.environ["P1_LOOPBACK"] = "1"
        os.execvp(
            "unshare", ["unshare", "-Urn", sys.executable, __file__, *sys.argv[1:]]
        )
    assert [i for _, i in socket.if_nameindex()] == ["lo"]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        fcntl.ioctl(s, 0x8914, struct.pack("16sH14x", b"lo", 1))


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        self.path = self.path.split("?")[0]
        if not self.path.endswith(("/responses", "/messages")):
            return self.send_error(404)
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "input" in req:
            opts = req["input"][0]["tools"]
        model = req["model"]
        names = [
            i.get("name", i.get("type"))
            for i in req.get("tools", opts if "input" in req else [])
        ]
        sysdata = req.get("system") or [
            i.get("content") for i in req["input"] if i.get("role") == "developer"
        ]
        prompt = any(
            PROMPT.decode() in str(i.get("content", ""))
            or any(
                isinstance(c, dict) and c.get("text") == PROMPT.decode()
                for c in i.get("content", []) or []
            )
            for i in req.get("messages", req.get("input", []))
            if i.get("role") == "user"
        )
        tools = [i for i in names if "eda" in i]
        count = len(self.server.trace)
        self.server.trace.append(
            dict(
                exact_prompt=prompt,
                tool_sha256=sha(json.dumps(TOOL, sort_keys=True).encode()),
                path=self.path,
                model=model,
                tools=names,
                effort=(req.get("reasoning") or req.get("output_config") or {}).get(
                    "effort"
                ),
                tool_return=getattr(self.server, "expected", "phase-ok")
                in json.dumps(req)
                if count
                else False,
                system_sha256=sha(json.dumps(sysdata).encode()),
            )
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def emit(kind, **kw):
            self.wfile.write(
                (
                    "event: "
                    + kind
                    + "\ndata: "
                    + json.dumps(dict(type=kind, **kw))
                    + "\n\n"
                ).encode()
            )

        call = not count
        args = {"command": getattr(self.server, "command", "cat input | tee output")}
        reply = getattr(self.server, "reply", "fixture done")
        if self.path.endswith("/messages"):
            msg = dict(
                id="msg_abc" + str(count),
                type="message",
                role="assistant",
                content=[],
                model=model,
                stop_reason=None,
                usage=dict(input_tokens=5, output_tokens=1),
            )
            emit("message_start", message=msg)
            b = (
                dict(
                    type="tool_use",
                    id="toolu_abc",
                    name=tools[0] if tools else "mcp__eda__run",
                    input={},
                )
                if call
                else dict(type="text", text="")
            )
            emit("content_block_start", index=0, content_block=b)
            emit(
                "content_block_delta",
                index=0,
                delta=dict(type="input_json_delta", partial_json=json.dumps(args))
                if call
                else dict(type="text_delta", text=reply),
            )
            emit("content_block_stop", index=0)
            emit(
                "message_delta",
                delta=dict(
                    stop_reason="tool_use" if call else "end_turn", stop_sequence=None
                ),
                usage=dict(output_tokens=4),
            )
            emit("message_stop")
        else:
            resp = dict(
                id="resp_" + str(count),
                model=model,
                object="response",
                status="in_progress",
                output=[],
            )
            emit("response.created", response=resp)
            item = (
                dict(
                    type="custom_tool_call",
                    name="exec",
                    namespace="functions",
                    call_id="tool1",
                    input="text(await tools.mcp__eda__run(" + json.dumps(args) + "))",
                    id="ctc_1",
                    status="completed",
                )
                if call
                else dict(
                    type="message",
                    role="assistant",
                    id="msg_1",
                    content=[dict(type="output_text", text=reply, annotations=[])],
                )
            )
            emit("response.output_item.added", output_index=0, item=item)
            emit("response.output_item.done", output_index=0, item=item)
            emit(
                "response.completed",
                response=dict(
                    resp,
                    status="completed",
                    output=[item],
                    usage=dict(input_tokens=5, output_tokens=4, total_tokens=9),
                ),
            )


async def test(route):
    fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    fake.trace = []
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:" + str(fake.server_port)
    events = []
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        sock = Path(tmp) / "eda.sock"
        app = Path(tmp) / "app"
        app.mkdir()
        (app / "input").write_text("phase-ok")

        async def execute(cmd):
            return await asyncio.to_thread(offline_run, app, cmd)

        srv = await asyncio.start_unix_server(
            Bridge(execute, events.append).call, path=sock
        )
        last_file = Path(tmp) / "last.txt"
        last_file.touch(mode=0o600)
        args = sandbox(sock, route) + [
            "--symlink",
            "/claude" if route.startswith("C") else "/codex",
            "/proc/self/exe",
        ]
        if route.startswith("C"):
            args += [
                "--ro-bind",
                "/proc",
                "/proc",
                "--cap-add",
                "CAP_SYS_ADMIN",
                "--cap-add",
                "CAP_SETPCAP",
                "--tmpfs",
                "/view",
                "--ro-bind",
                str(ROOT / "fixture_init.py"),
                "/init.py",
            ]
        else:
            args += [
                "--ro-bind",
                str(
                    Path(shutil.which("codex"))
                    .resolve()
                    .with_name("codex-code-mode-host")
                ),
                "/codex-code-mode-host",
                "--bind",
                str(last_file),
                "/work/last.txt",
            ]
        if route.startswith("C"):
            args += [
                "--setenv",
                "ANTHROPIC_BASE_URL",
                base,
                "--setenv",
                "ANTHROPIC_API_KEY",
                "dummy",
                "--setenv",
                "ENABLE_TOOL_SEARCH",
                "0",
                "/usr/bin/python3",
                "-I",
                "/init.py",
            ] + claude(IDS[route])[1:]
        else:
            args += (
                [
                    "--setenv",
                    "CODEX_API_KEY",
                    "dummy",
                    "--setenv",
                    "OPENAI_BASE_URL",
                    base + "/v1",
                ]
                + codex(IDS[route])[:-1]
                + ["--output-last-message", "/work/last.txt"]
                + [
                    "-c",
                    'model_provider="fixture"',
                    "-c",
                    'model_providers.fixture={name="Fixture",base_url="'
                    + base
                    + '/v1",wire_api="responses",env_key="CODEX_API_KEY",request_max_retries=0,stream_max_retries=0}',
                    "-",
                ]
            )
        async with srv:
            p = await asyncio.create_subprocess_exec(
                *args, stdin=-1, stdout=-1, stderr=-1, cwd=tmp
            )
            try:
                out, err = await asyncio.wait_for(p.communicate(PROMPT), 30)
            except asyncio.TimeoutError:
                p.kill()
                out, err = await p.communicate()
        ok = (app / "output").exists() and (app / "output").read_bytes() == b"phase-ok"
        from live import parse, terminal_event

        last = {}
        done = False
        for line in out.splitlines():
            event = json.loads(line)
            if event.get("type") in ("turn.started", "item.started", "item.completed"):
                done = False
                last = {}
            if event.get("type") == "turn.completed":
                done = True
            parsed = parse(event)
            if parsed and parsed["type"] == "assistant":
                last = parsed
        confirmed = bool(
            p.returncode == 0
            and terminal_event(route, last, done, last_file.read_text())
        )
        result = dict(
            terminal_confirmed=confirmed,
            route=route,
            mode="LOCAL_FIXTURE",
            network="loopback-only",
            exit=p.returncode,
            requests=fake.trace,
            events=events,
            file_ok=ok,
        )
        print(json.dumps(result), flush=True)
        if not ok:
            print("fixture failed", route, file=sys.stderr)
        return (
            ok
            and confirmed
            and p.returncode == 0
            and len(fake.trace) == 2
            and fake.trace[-1]["tool_return"]
            and all(
                x["model"] == IDS[route] and x["effort"] == "high" for x in fake.trace
            )
        )


if __name__ == "__main__":
    init()
    sys.exit(not all([asyncio.run(test(r)) for r in sys.argv[1:] or IDS]))
