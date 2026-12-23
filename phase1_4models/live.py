"""Harbor agent and native client transport. No credential is passed to environment.exec."""

import asyncio, os, json, shutil, time, re, tempfile
from pathlib import Path
from harbor.agents.base import BaseAgent
from adapters import Bridge, IDS, sandbox, claude, codex
from core import ROOT, RAW, SLOTS, load, prompt, plan


def safe(text):
    s = re.sub(
        r"(?i)(?:sk-[\w-]{8,}|(?:bearer|api[_-]?key|token|authorization)\s*[:= ]\s*\S+|eyJ[\w.-]{24,})",
        "[redacted]",
        text,
    )
    return s[:16000]


def parse(x):
    # Whitelist public records. Do not persist raw CLI output, thinking blocks or environment.
    t = x.get("type")
    a = x.get("item", {})
    if t == "item.completed" and a.get("type") == "agent_message":
        return dict(type="assistant", text=safe(a["text"]))
    if t == "result" and not x.get("is_error"):
        return dict(type="assistant", text=safe(x.get("result", "")))
    if t in ("turn.completed", "result") and x.get("usage"):
        return dict(
            type="usage", usage={k: v for k, v in x["usage"].items() if type(v) == int}
        )
    if t == "system" and x.get("subtype") == "init":
        return dict(type="init", model=x.get("model"), tools=x.get("tools", []))
    if t == "assistant" and x.get("message", {}).get("model"):
        return dict(type="model", model=x["message"]["model"])


def launch_cmd(route, sock, ns):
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
    return (
        cmd
        + ["/usr/bin/python3", "-I", "/boot.py"]
        + (claude if c else codex)(IDS[route])
    )


async def session(route, body, execute, out, ns):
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
        sock = Path(tmp) / "eda.sock"
        srv = await asyncio.start_unix_server(
            Bridge(execute, emit).call, path=sock, limit=256000
        )
        async with srv:
            p = await asyncio.create_subprocess_exec(
                *launch_cmd(route, sock, ns),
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
                    if e:
                        emit(e)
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

    async def run(self, instruction, environment, context):
        start = time.monotonic()

        async def execute(command):
            remaining = int(57600 - (time.monotonic() - start))
            if remaining <= 0:
                raise asyncio.TimeoutError()
            result = await environment.exec(
                command=command, cwd="/app", user="ic_atlas", timeout_sec=remaining
            )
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
