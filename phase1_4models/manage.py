"""Compile TrialConfig, lock attempts, check approvals and launch only the frozen pilot."""

from core import *
from adapters import IDS
import receipts
from platform_check import calibration_ok, private_proc
from harbor.models.trial.config import TrialConfig
from live import session, NativeAgent
import argparse, os, fcntl, uuid, time, asyncio, subprocess, secrets

PROBE_PROMPT = b"Use the eda run tool to read /app/challenge, compute its SHA-256 with sha256sum and write only the lowercase digest to /app/answer. Return the digest."
BASE = RAW / "attempts"
AUTH = ROOT / "configs/authorization.json"
RUNNER = "ic_atlas_harbor.digital.runner"


def config(x, name):
    obj = dict(
        task=dict(path=str(TASK / x["design"])),
        agent=dict(
            import_path="live:NativeAgent",
            model_name=IDS[x["route"]],
            kwargs=dict(slot=x["run_id"], attempt=name),
        ),
        trials_dir=str(BASE / name),
        trial_name="trial",
    )
    TrialConfig.model_validate(obj)
    return obj


def compile_configs():
    verify()
    dest = ROOT / "configs/pilot"
    dest.mkdir(exist_ok=True)
    for x in SLOTS[:8]:
        c = config(x, x["run_id"])
        save(dest / (x["run_id"] + ".json"), c)
        NativeAgent(
            logs_dir=dest, model_name=c["agent"]["model_name"], **c["agent"]["kwargs"]
        )
    print("8 Harbor TrialConfig validated, 88 unscheduled for execution")


def previous(key):
    return sorted(
        [p for p in BASE.glob(key + "-*") if p.is_dir()],
        key=lambda p: p.stat().st_mtime_ns,
    )


def eligible(history, probe=False, retry=False):
    if not history:
        return True
    if probe or len(history) != 1 or not retry:
        return False
    return history[0] == "INFRA"


def status(p):
    verified = receipts.state(p)
    if verified != "VERIFIED":
        return verified
    meta = load(p / "start.json")
    r = load(p / "receipt.json")
    if meta["stage"] == "probe":
        return (
            "PROBE_OK"
            if load(p / "end.json")["ok"] is True
            and not r.get("infra_confirmed")
            and meta["input_sha256"] == plan.sha(PROBE_PROMPT)
            and r.get("tool_return_verified") is True
            and (p / "probe_check.json").is_file()
            and load(p / "end.json").get("probe_check_sha256")
            == receipts.pin(p / "probe_check.json")
            and load(p / "probe_check.json").get("match") is True
            else "PROBE_FAILED"
        )
    try:
        grade = judge(p / "trial")
        if not load(p / "end.json")["ok"] and not grade["timeout"]:
            return "UNVERIFIABLE"
        if r.get("infra_confirmed") or not r.get("tool_return_verified"):
            return "UNVERIFIABLE"
    except (ValueError, KeyError, TypeError, OSError):
        return "INFRA" if r.get("infra_confirmed") is True else "UNVERIFIABLE"
    return "VALID"


def channel(route):
    return "ssy" if route.startswith("C") else "chatgpt"


def limits(x, stage):
    if not AUTH.is_file():
        raise SystemExit("BLOCKED_BUDGET: no authorization record")
    try:
        return receipts.authorize(BASE, x, stage, load(AUTH))
    except receipts.OutsideScope:
        raise SystemExit("BLOCKED_SCOPE: stage not authorized") from None
    except receipts.MissingReview:
        raise SystemExit(
            "BLOCKED_EVIDENCE: missing reviewed channel or credential record"
        ) from None
    except (receipts.Mismatch, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            "BLOCKED_BRIDGE: unverified deployment or evidence " + type(exc).__name__
        ) from None
    except (KeyError, ValueError, TypeError):
        raise SystemExit(
            "BLOCKED_BUDGET: review grant, pending receipts and quota"
        ) from None


async def probe(route, body, out, ns, nonce):
    from cpu_docker.guest.bridge_test import main as isolated

    async def challenge(env, execute, root):
        data = root / "challenge"
        data.write_text(nonce)
        data.chmod(0o444)
        await env.upload_file(data, "/app/challenge")
        await asyncio.wait_for(session(route, body, execute, out, ns), 180)
        result = await execute(
            'test -f answer && test ! -L answer && test "$(stat -c %s answer)" -le 128 && cat answer'
        )
        digest = plan.sha(nonce.encode())
        events = [
            json.loads(l) for l in (out / "public.jsonl").read_text().splitlines()
        ]
        ok = (
            result["exit"] == 0
            and result["stdout"].strip() == digest
            and any(e.get("type") == "tool" and e.get("exit") == 0 for e in events)
            and any(
                e.get("type") == "final" and digest in e.get("text", "") for e in events
            )
        )
        save(
            out / "probe_check.json",
            dict(
                input_sha256=digest,
                file_sha256=plan.sha(result["stdout"].encode()),
                match=ok,
            ),
        )
        return ok

    return await isolated(challenge)


def start(x, stage, retry=False):
    isprobe = stage == "probe"
    key = "probe-" + x["route"] if isprobe else x["run_id"]
    h = [status(p) for p in previous(key)]
    if not eligible(h, isprobe, retry):
        print("skip", key, h)
        return
    b = limits(x, stage)
    if retry and not b.get("retry_infra", False):
        raise SystemExit("retry not approved")
    cli = (
        os.environ.get("CLAUDE_BIN", "claude")
        if x["route"].startswith("C")
        else "codex"
    )
    if (
        receipts.version(x["route"])
        not in subprocess.check_output(
            [cli, "--version"], text=True, timeout=15
        ).split()
    ):
        raise SystemExit("BLOCKED_VERSION")
    if not private_proc():
        raise SystemExit("BLOCKED_BRIDGE: private proc")
    if x["route"].startswith("C"):
        f = Path(os.getenv("SSY_AUTH_FILE", ""))
        if not f.is_file() or f.stat().st_mode & 0o077:
            raise SystemExit("BLOCKED_MODEL: credential")
    else:
        if not (
            Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex"))) / "auth.json"
        ).is_file():
            raise SystemExit("BLOCKED_MODEL: login")
    if not isprobe:
        if not calibration_ok():
            raise SystemExit("BLOCKED_CALIBRATION")
        for earlier in SLOTS[: int(x["order"]) - 1]:
            h = [status(p) for p in previous(earlier["run_id"])]
            if not h or h[-1] not in ("VALID", "UNVERIFIABLE", "INFRA"):
                raise SystemExit("BLOCKED_ORDER: " + earlier["run_id"])
        probes = previous("probe-" + x["route"])
        if [status(p) for p in probes] != ["PROBE_OK"] or any(
            load(p / "limits.json").get(k) != b[k]
            for p in probes
            for k in ("target", "network")
        ):
            raise SystemExit("BLOCKED_MODEL: no proof")
    if any(
        status(p) in ("RUNNING", "PENDING_REVIEW") for p in BASE.iterdir() if p.is_dir()
    ):
        raise SystemExit("previous attempt pending")
    name = key + "-" + uuid.uuid4().hex[:12]
    out = BASE / name
    out.mkdir()
    nonce = secrets.token_hex(24)
    body = PROBE_PROMPT if isprobe else prompt(x)
    save(
        out / "start.json",
        dict(
            attempt=name,
            stage=stage,
            run_id=key,
            route=x["route"],
            canonical_model=x["canonical_model"],
            requested=IDS[x["route"]],
            effort="high",
            commit=plan.PIN,
            channel=channel(x["route"]),
            input_sha256=plan.sha(body),
            start=time.time(),
        ),
    )
    save(out / "limits.json", b)
    if isprobe:
        try:
            ok = asyncio.run(probe(x["route"], body, out, b["netns"], nonce))
        except Exception as exc:
            save(
                out / "end.json",
                dict(time=time.time(), ok=False, error=type(exc).__name__),
            )
            raise SystemExit(
                "Probe failed. Preserve and review attempt " + name
            ) from None
    else:
        save(out / "trial_config.json", config(x, name))
        with (out / "runner.log").open("xb") as f:
            code = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    RUNNER,
                    "--config",
                    str(out / "trial_config.json"),
                ],
                cwd=ROOT / "atlas",
                env=dict(os.environ, P1_LAUNCH=name),
                stdout=f,
                stderr=subprocess.STDOUT,
            ).returncode
        ok = code == 0
    end = dict(time=time.time(), ok=ok)
    if isprobe:
        end["probe_check_sha256"] = receipts.pin(out / "probe_check.json")
    save(out / "end.json", end)
    print(name, status(out))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["compile", "probe", "single", "resume"])
    parser.add_argument("target", nargs="?")
    parser.add_argument("--retry-infra", action="store_true")
    a = parser.parse_args()
    verify()
    BASE.mkdir(parents=True, exist_ok=True)
    if a.action == "compile":
        return compile_configs()
    if a.action == "probe":
        matches = [x for x in SLOTS[:8] if x["route"] == a.target][:1]
    else:
        matches = [
            x for x in SLOTS[:8] if a.action == "resume" or x["run_id"] == a.target
        ]
    if not matches:
        parser.error("not in pilot")
    with (BASE / ".lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for x in matches:
            try:
                key = "probe-" + x["route"] if a.action == "probe" else x["run_id"]
                count = len(previous(key))
                start(x, "probe" if a.action == "probe" else "pilot", a.retry_infra)
                if len(previous(key)) > count:
                    break
            except SystemExit as exc:
                if a.action != "resume" or not str(exc).startswith("BLOCKED_MODEL"):
                    raise
                print(x["run_id"], str(exc))


if __name__ == "__main__":
    main()
