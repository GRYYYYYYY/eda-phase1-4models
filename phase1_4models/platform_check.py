"""Local evidence for the live target. Never accept UML or the published snapshot."""

import hashlib, json, os, shutil, subprocess, time
from pathlib import Path
from core import ROOT, RAW, plan, load, judge


def run(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=12).strip()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def private_proc():
    try:
        return _test_private_proc()
    except (OSError, subprocess.TimeoutExpired):
        return False


def _test_private_proc():
    return (
        subprocess.run(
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
            timeout=10,
        ).returncode
        == 0
    )


def platform_id():
    target = (
        os.environ.get("DOCKER_HOST")
        or run(
            "docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
        ).decode()
    )
    if (
        not target.startswith("unix://")
        or not Path(target[7:]).is_socket()
        or os.environ.get("DOCKER_CONTEXT")
    ):
        raise ValueError("local Docker socket required")
    info = json.loads(run("docker", "info", "--format", "{{json .}}"))
    if (
        info["CgroupVersion"] != "2"
        or "uml" in info["KernelVersion"].lower()
        or not info.get("ID")
    ):
        raise ValueError("unsupported deployment")
    identity = [
        target,
        info["ID"],
        info["KernelVersion"],
        info["ServerVersion"],
        plan.PIN,
        run("docker", "compose", "version").decode(),
        run("docker", "buildx", "version").decode(),
        sha((ROOT / "requirements.lock").read_bytes()),
        sha((ROOT / "atlas/adapters/ic_atlas_harbor/digital/runner.py").read_bytes()),
    ]
    return sha(json.dumps(identity).encode())


def network_id(ns):
    if not ns or os.stat(ns).st_ino == os.stat("/proc/self/ns/net").st_ino:
        raise ValueError("missing provider namespace")
    args = ["nsenter", "--net=" + ns]
    rules = run(*args, "nft", "-s", "list", "ruleset")
    if b"hook output" not in rules or b"policy drop" not in rules:
        raise ValueError("need reviewed default-deny output rules")
    return sha(
        b"\n".join(
            [
                run(*args, "readlink", "/proc/self/ns/net"),
                rules,
                run(*args, "ip", "route", "show", "table", "all"),
            ]
        )
    )


def calibration_ok(raw=RAW):
    try:
        target = platform_id()
        latest = {}
        for f in (raw / "calibration").glob("gcd-*.json"):
            meta = load(f)
            if meta.get("target") != target:
                continue
            key = meta["check"]
            if key not in latest or latest[key][0]["start"] < meta["start"]:
                latest[key] = (meta, f.with_suffix(""))
        from ic_atlas_harbor.digital import runner

        for check in ("noop", "oracle"):
            m, p = latest[check]
            if (
                m["trial"] != p.name
                or m["design"] != "gcd"
                or m["exit"] != 0
                or m["commit"] != plan.PIN
            ):
                return False
            grade = judge(p, check)
            if (
                grade["timeout"]
                or grade["qualified"] != (check == "oracle")
                or abs(grade["quality"] - int(check == "oracle")) >= 0.001
            ):
                return False
            iso = load(p / "isolation.json")
            if (
                iso["pids_limit"] != 4096
                or iso["cap_drop"] != ["ALL"]
                or set(iso["cap_add"]) != set(runner.CAPABILITIES)
            ):
                return False
            layer = load(p.with_suffix(".storage"))
            if (
                layer["container"] != iso["container_id"]
                or layer["bytes"] != 30 * 2**30
            ):
                return False
            src = ROOT / "atlas/tasks/spec2gds/digital/gcd"
            if iso["context_sha256"] != runner.context_identity(
                src / "environment"
            ) or load(p / "source_tests_manifest.json") != runner.test_manifest(
                src / "tests"
            ):
                return False
            if load(p / "runtime_config.json")["storage_mb"] != 30720:
                return False
            if (
                run(
                    "docker", "image", "inspect", "--format", "{{.Id}}", grade["image"]
                ).decode()
                != grade["image"]
            ):
                return False
        return True
    except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError):
        return False


def inspect():
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    cache = (
        load(home / "models_cache.json")
        if (home / "models_cache.json").is_file()
        else {}
    )
    binary = home.parents[1] / "claude-code/node_modules/.bin/claude"
    data = dict(
        timestamp=time.time(),
        docker_cli=bool(shutil.which("docker")),
        default_socket=Path("/var/run/docker.sock").is_socket(),
        docker_host_configured=bool(os.getenv("DOCKER_HOST")),
        private_proc=private_proc(),
        cgroup_writable=os.access("/sys/fs/cgroup", os.W_OK),
        kvm=Path("/dev/kvm").exists(),
        netns_count=len(list(Path("/run/netns").glob("*"))),
        target_gcd=calibration_ok(),
        approval=(ROOT / "configs/authorization.json").is_file(),
        review_index=(ROOT / "configs/private/reviewed.json").is_file(),
        private_attempts=len(list((RAW / "attempts").glob("*/start.json"))),
        codex_cache_date=cache.get("fetched_at"),
        codex_cache_version=cache.get("client_version"),
        codex_models=[
            dict(
                slug=m["slug"],
                high=any(
                    y.get("effort") == "high"
                    for y in m.get("supported_reasoning_levels", [])
                ),
            )
            for m in cache.get("models", [])
            if m["slug"] in ("gpt-6.1-sol", "gpt-6.3-astra")
        ],
    )
    for k, cmd in {
        "codex": ["codex", "--version"],
        "claude": [str(binary), "--version"],
    }.items():
        try:
            data[k] = run(*cmd).decode().split()[int(k == "codex")]
        except Exception:
            data[k] = "unknown"
    try:
        data["target"] = platform_id()
    except Exception:
        data["target"] = "BLOCKED_BRIDGE"
    return data


if __name__ == "__main__":
    print(json.dumps(inspect(), indent=2))
