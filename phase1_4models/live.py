"""Harbor agent and native client transport. No credential is passed to environment.exec."""

import asyncio, os, json, shutil, time, re, tempfile
from pathlib import Path
from harbor.agents.base import BaseAgent
from adapters import Bridge, IDS, sandbox, claude, codex
from core import ROOT, RAW, SLOTS, load, prompt, plan, classify, PARSER_VERSION


def safe(text):
    s = re.sub(
        r"(?i)(?:sk-[\w-]{8,}|(?:bearer|api[_-]?key|token|authorization)\s*[:= ]\s*\S+|eyJ[\w.-]{24,})",
        "[redacted]",
        text,
    )
    s = re.sub(
        r"(?i)(?:\bgh[pousr]_[a-z0-9_]+|github_pat_\S+|(?:password|secret|cookie|access_token)\s*[:=]\s*\S+|https?://\S+@\S+|/inspire/\S+)",
        "[redacted]",
        s,
    )
    return s[:16000]


def parse(x):
    # Whitelist public records. Do not persist raw CLI output, thinking blocks or environment.
    t = x.get("type")
    a = x.get("item", {})
    if t == "item.completed" and a.get("type") == "agent_message":
        return dict(
            type="assistant",
            text=safe(a["text"]),
            source="codex",
            phase=a.get("phase", "unknown"),
        )
    if t == "result" and not x.get("is_error"):
        return dict(
            type="assistant",
            text=safe(x.get("result") or ""),
            source="claude",
            terminal=x.get("subtype") == "success" and isinstance(x.get("result"), str),
            truncated=len(x.get("result") or "") > 16000,
        )
    if t in ("turn.completed", "result") and x.get("usage"):
        return dict(
            type="usage", usage={k: v for k, v in x["usage"].items() if type(v) == int}
        )
    if t == "system" and x.get("subtype") == "init":
        return dict(type="init", model=x.get("model"), tools=x.get("tools", []))
    if t == "assistant" and x.get("message", {}).get("model"):
        return dict(type="model", model=x["message"]["model"])


def launch_cmd(route, sock, ns, final_file):
    home = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
    c = route.startswith("C")
    if os.stat(ns).st_ino == os.stat("/proc/self/ns/net").st_ino:
        raise ValueError("host network")
    cmd = (
        ["nsenter", "--net=" + ns]
        + sandbox(sock, route)
        + [
            "--proc",
            "/proc",
            "--ro-bind",
            "/etc/ssl/certs",
            "/etc/ssl/certs",
            "--ro-bind",
            "/etc/resolv.conf",
            "/etc/resolv.conf",
            "--ro-bind",
            str(ROOT / "client_boot.py"),
            "/boot.py",
        ]
    )
    if c:
        cmd += [
            "--ro-bind",
            str(Path(os.environ["SSY_AUTH_FILE"]).resolve(strict=True)),
            "/auth",
        ]
    else:
        cmd += [
            "--ro-bind",
            str(home / "auth.json"),
            "/home/client/.codex/auth.json",
            "--ro-bind",
            str(
                Path(shutil.which("codex")).resolve().with_name("codex-code-mode-host")
            ),
            "/codex-code-mode-host",
        ]
    client = (claude if c else codex)(IDS[route])
    if not c:
        cmd += ["--bind", str(final_file), "/work/last.txt"]
        client[-1:-1] = ["--output-last-message", "/work/last.txt"]
    return cmd + ["/usr/bin/python3", "-I", "/boot.py"] + client


def terminal_event(route, last, turn_done, saved):
    if route.startswith("C"):
        if not last.get("terminal"):
            return None
        text = last["text"]
    else:
        if (
            not turn_done
            or last.get("phase") in ("commentary", "analysis")
            or not saved.strip()
        ):
            return None
        text = safe(saved.strip())
        if text != last.get("text", "").strip():
            return None
    truncated = last.get("truncated", False) or len(saved) > 16000
    return dict(
        type="final",
        confirmed=True,
        text=text,
        parser=PARSER_VERSION,
        decision="unknown" if truncated else classify(text, PARSER_VERSION),
        truncated=truncated,
        source=last["source"],
    )


async def session(route, body, execute, out, ns):
    from platform_check import network_id, platform_id

    limits = load(out / "limits.json")
    if network_id(ns) != limits["network"] or platform_id() != limits["target"]:
        raise RuntimeError("changed isolation")
    events = out / "public.jsonl"

    def emit(e):
        with events.open("a") as f:
            print(
                json.dumps(
                    dict(e, ts=time.time(), training_use="evaluation_only"),
                    ensure_ascii=False,
                ),
                file=f,
            )

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        final_file = Path(tmp) / "last.txt"
        final_file.touch(mode=0o600)
        last = {}
        done = False
        sock = Path(tmp) / "eda.sock"
        srv = await asyncio.start_unix_server(
            Bridge(execute, emit).call, path=sock, limit=256000
        )
        async with srv:
            p = await asyncio.create_subprocess_exec(
                *launch_cmd(route, sock, ns, final_file),
                cwd=tmp,
                env={"PATH": os.environ["PATH"]},
                stdin=-1,
                stdout=-1,
                stderr=-3,
                limit=16777216,
            )
            try:
                p.stdin.write(body)
                await p.stdin.drain()
                p.stdin.close()
                async for line in p.stdout:
                    x = json.loads(line)
                    e = parse(x)
                    if x.get("type") in (
                        "turn.started",
                        "item.started",
                        "item.completed",
                    ):
                        done = False
                        last = {}
                    if x.get("type") == "turn.completed":
                        done = True
                    if e:
                        emit(e)
                        if e["type"] == "assistant":
                            last = e
                    if x.get("type") == "result" and x.get("usage"):
                        emit(parse(dict(type="turn.completed", usage=x["usage"])))
                    if (
                        e
                        and e.get("model")
                        and e["model"] not in (IDS[route], plan.ROUTES[route][2])
                    ):
                        raise RuntimeError("unexpected model")
                    if x.get("is_error") or x.get("type") == "turn.failed":
                        raise RuntimeError("client failure")
                if await p.wait():
                    raise RuntimeError("client exit")
                with final_file.open() as f:
                    end = terminal_event(route, last, done, f.read(16001))
                if end:
                    emit(end)
            finally:
                if p.returncode is None:
                    p.kill()
                    await p.wait()


class NativeAgent(BaseAgent):
    @staticmethod
    def name():
        return "phase1-native"

    def version(self):
        return "1.0"

    def __init__(self, *a, slot, attempt, **kw):
        self.slot = next(x for x in SLOTS[:8] if x["run_id"] == slot)
        self.out = RAW / "attempts" / attempt
        super().__init__(*a, **kw)

    async def setup(self, environment):
        from ic_atlas_harbor.digital.runner import GuardedDockerEnvironment

        if (
            not isinstance(environment, GuardedDockerEnvironment)
            or environment._reference_check is not None
        ):
            raise ValueError("guard")
        p = load(environment.trial_paths.trial_dir / "execution_policy.json")
        if (
            p["mode"] != "solving-rollout"
            or p["solution_injection_authorized"] is not False
        ):
            raise ValueError("policy")
        if (
            self.model_name != IDS[self.slot["route"]]
            or environment.trial_paths.trial_dir.resolve() != self.out / "trial"
        ):
            raise ValueError("identity")
        if os.getenv("P1_LAUNCH") != self.out.name:
            raise ValueError("use controlled launcher")
        check = await environment.exec(
            command="""set -eu
test "$(id -u)" = 2000
test "$(ls /sys/class/net)" = lo
test "$(df -Pk / | tail -1 | awk '{print $2}')" = 31457280
test -z "$(env | cut -d= -f1 | grep -Ei 'token|api_key|password|secret' || true)"
for path in /run/docker.sock /var/run/docker.sock /tests /solution /auth /inputs /root/.codex; do test ! -r "$path"; done""",
            cwd="/app",
            user="ic_atlas",
            timeout_sec=20,
        )
        if check.return_code:
            raise RuntimeError("live task isolation check")

    async def run(self, instruction, environment, context):
        start = time.monotonic()

        async def execute(command):
            remaining = int(57600 - (time.monotonic() - start))
            if remaining <= 0:
                raise asyncio.TimeoutError()
            record = os.getenv("P1_PAIR_TRACE") == "1"
            if record:
                def append_tool(event):
                    with (self.out / "private-tools.jsonl").open("a") as f:
                        print(json.dumps(dict(event, timestamp=time.time(), training_use="evaluation_only"),
                                         ensure_ascii=False),file=f)
                append_tool(dict(event="start",command=command))
            result = await environment.exec(
                command=command, cwd="/app", user="ic_atlas", timeout_sec=remaining
            )
            if record:
                append_tool(dict(event="result", exit=result.return_code, stdout=result.stdout or "",
                                 stderr=result.stderr or ""))
            return dict(
                exit=result.return_code,
                stdout=(result.stdout or "")[-60000:],
                stderr=(result.stderr or "")[-60000:],
            )

        await session(
            self.slot["route"],
            prompt(self.slot),
            execute,
            self.out,
            load(self.out / "limits.json")["netns"],
        )
