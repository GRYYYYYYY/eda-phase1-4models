"""Compile TrialConfig, lock attempts, check approvals and launch only the frozen pilot."""

from core import *
from adapters import IDS, offline_run
from harbor.models.trial.config import TrialConfig
from live import session, NativeAgent
import argparse, os, fcntl, uuid, time, asyncio, subprocess, secrets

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
    if not (p / "end.json").exists():
        return "RUNNING"
    meta = load(p / "start.json")
    if not (p / "receipt.json").exists():
        return "PENDING_REVIEW"
    r = load(p / "receipt.json")
    expected = "2.1.355" if meta["route"].startswith("C") else "0.179.0"
    if not r.get("proof_ref") or r.get("client_version") != expected:
        return "PENDING_REVIEW"
    if r.get("attempt") != p.name or not route_ok(meta, r):
        return "QUARANTINE"
    if meta["stage"] == "probe":
        return (
            "PROBE_OK"
            if load(p / "end.json")["ok"] and r.get("tool_return_verified") is True
            else "PROBE_FAILED"
        )
    try:
        judge(p / "trial")
    except (ValueError, KeyError, TypeError, OSError):
        return "INFRA" if r.get("infra_confirmed") is True else "UNVERIFIABLE"
    return "VALID"


def calibration_ok():
    good = set()
    for f in (RAW / "calibration").glob("gcd-*.json"):
        m = load(f)
        try:
            a = judge(f.with_suffix(""), m["check"])
        except (ValueError, KeyError, OSError, TypeError):
            continue
        if (
            m["check"] == "oracle" and a["qualified"] and abs(a["quality"] - 1) < 0.001
        ) or (m["check"] == "noop" and not a["qualified"]):
            good.add(m["check"])
    return len(good) == 2


def channel(route):
    return "ssy" if route.startswith("C") else "chatgpt"


def positive(n):
    return type(n) in (int, float) and math.isfinite(n) and n > 0


def limits(x, stage):
    if not AUTH.is_file():
        raise SystemExit("BLOCKED_BUDGET: no authorization record")
    a = load(AUTH)
    r = x["route"]
    ch = channel(r)
    b = a["channels"][ch]
    if (
        a.get("approved") is not True
        or a.get("concurrency") != 1
        or not a.get("record")
        or not all(positive(b[k]) for k in [stage, "total"])
        or not b.get("meter")
        or not b.get("unit")
        or b.get("external_hard_stop") is not True
    ):
        raise SystemExit("BLOCKED_BUDGET")
    if a["routes"].get(r) != IDS[r]:
        raise SystemExit("BLOCKED_MODEL")
    if (
        not b.get("egress_verified")
        or not b.get("netns")
        or not Path(b["netns"]).exists()
    ):
        raise SystemExit("BLOCKED_BRIDGE")
    reserved = sum(
        load(p)[load(p.parent / "start.json")["stage"]]
        for p in BASE.glob("*/limits.json")
        if load(p.parent / "start.json")["channel"] == ch
    )
    if reserved + b[stage] > b["total"]:
        raise SystemExit("budget exhausted")
    print(
        "maximum",
        b[stage],
        b["unit"],
        "channel reserved",
        reserved,
        "of",
        b["total"],
        "serial, stop on mismatch or missing receipt",
        flush=True,
    )
    return b


async def probe(route, body, out, ns, nonce):
    with __import__("tempfile").TemporaryDirectory(dir="/tmp") as tmp:
        app = Path(tmp)
        (app / "challenge").write_text(nonce)

        async def execute(cmd):
            return await asyncio.to_thread(offline_run, app, cmd, 30)

        await asyncio.wait_for(session(route, body, execute, out, ns), 180)
        result = app / "answer"
        ok = (
            result.is_file()
            and not result.is_symlink()
            and result.stat().st_size < 200
            and result.read_text().strip() == plan.sha(nonce.encode())
        )
        if ok:
            save(
                out / "probe_check.json",
                dict(
                    input_sha256=plan.sha(nonce.encode()),
                    file_sha256=plan.sha(result.read_bytes()),
                    match=True,
                ),
            )
        return ok and any(
            json.loads(l).get("exit") == 0
            for l in (out / "public.jsonl").read_text().splitlines()
        )


def start(x, stage, retry=False):
    isprobe = stage == "probe"
    key = "probe-" + x["route"] if isprobe else x["run_id"]
    h = [status(p) for p in previous(key)]
    if not eligible(h, isprobe, retry):
        print("skip", key, h)
        return
    b = limits(x, stage)
    cli = "claude" if x["route"].startswith("C") else "codex"
    version = subprocess.check_output([cli, "--version"], text=True).split()
    if ("2.1.355" if cli == "claude" else "0.179.0") not in version:
        raise SystemExit("BLOCKED_VERSION")
    if subprocess.run(
        [
            "bwrap",
            "--unshare-all",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/lib",
            "lib",
            "--symlink",
            "usr/lib64",
            "lib64",
            "--proc",
            "/proc",
            "/usr/bin/true",
        ],
        capture_output=True,
    ).returncode:
        raise SystemExit("BLOCKED_BRIDGE: private proc")
    if not isprobe:
        if not calibration_ok():
            raise SystemExit("BLOCKED_CALIBRATION")
        if [status(p) for p in previous("probe-" + x["route"])] != ["PROBE_OK"]:
            raise SystemExit("BLOCKED_MODEL: no proof")
    if any(
        status(p) in ("RUNNING", "PENDING_REVIEW") for p in BASE.iterdir() if p.is_dir()
    ):
        raise SystemExit("previous attempt pending")
    name = key + "-" + uuid.uuid4().hex[:12]
    out = BASE / name
    out.mkdir()
    nonce = secrets.token_hex(24)
    body = (
        b"Use the eda run tool to read /app/challenge, compute its SHA-256 with sha256sum and write only the lowercase digest to /app/answer. Return the digest."
        if isprobe
        else prompt(x)
    )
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
    save(out / "end.json", dict(time=time.time(), ok=ok))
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
                start(x, "probe" if a.action == "probe" else "pilot", a.retry_infra)
            except SystemExit as exc:
                if a.action != "resume" or not str(exc).startswith("BLOCKED_MODEL"):
                    raise
                print(x["run_id"], str(exc))


if __name__ == "__main__":
    main()
