"""Run in the offline VM only. Separate containers for the baseline and controlled change."""

import hashlib
import json
import os
import subprocess as sp
from pathlib import Path

os.umask(0o077)
cfg = json.loads(Path("/params.json").read_text())
base = Path("/inputs/atlas/tasks/spec2gds/digital/gcd/environment")
assert not Path("/inspire").exists() and base.is_dir()
assert {
    str(f.relative_to(base)): hashlib.sha256(f.read_bytes()).hexdigest()
    for f in base.rglob("*")
    if f.is_file()
} == cfg["context"]
files = {Path(k).name: v for k, v in cfg["context"].items() if k.startswith("spec/")}
assert len(files) == 3


def docker(*args):
    return sp.check_output(["docker", *args], text=True).strip()


def measure(image, label):
    print("BEGIN", label, flush=True)
    args = ["--cap-drop", "ALL"]
    for cap in ["CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID"]:
        args += ["--cap-add", cap]
    cid = docker(
        "run",
        "-d",
        "--pull",
        "never",
        "--network",
        "none",
        "--user",
        "ic_atlas",
        "--cpus",
        "16",
        "--memory",
        "24576m",
        "--pids-limit",
        "4096",
        *args,
        "--entrypoint",
        "/bin/sleep",
        image,
        "infinity",
    )
    try:
        for variant in ["original", "directory_0555"]:
            if variant == "directory_0555":
                docker("exec", "-u", "0", cid, "chmod", "0555", "/app/spec")
            r = json.loads(
                docker(
                    "exec",
                    "-u",
                    "ic_atlas",
                    "-w",
                    "/app",
                    cid,
                    "/usr/bin/python3",
                    "-I",
                    "-c",
                    Path("/inside.py").read_text(),
                    json.dumps(dict(files=files, tools=True)),
                )
            )
            with open("/out/checks.jsonl", "a") as f:
                print(
                    json.dumps(
                        dict(image=image, label=label, variant=variant, result=r)
                    ),
                    file=f,
                )
            print(
                "CHECK",
                label,
                variant,
                r["mode"],
                sum(i["read"] for i in r["files"].values()),
                "of 3, official_selfcheck",
                r["official_selfcheck"],
                flush=True,
            )
    finally:
        docker("rm", "-f", cid)


print("Docker", docker("version", "--format", "{{.Server.Version}}"), flush=True)
measure(cfg["image"], "archived")
print("BEGIN offline rebuild", flush=True)
with open("/out/build.log", "w") as log:
    rc = sp.run(
        [
            "docker",
            "build",
            "--no-cache",
            "--pull=false",
            "--network=none",
            "--progress=plain",
            "--iidfile",
            "/tmp/newid",
            str(base),
        ],
        stdout=log,
        stderr=sp.STDOUT,
    ).returncode
if rc:
    print("REBUILD_FAILED", rc, flush=True)
    print("\n".join(Path("/out/build.log").read_text().splitlines()[-5:]), flush=True)
else:
    measure(Path("/tmp/newid").read_text().strip(), "rebuilt")
print("DIAG_DONE", flush=True)
