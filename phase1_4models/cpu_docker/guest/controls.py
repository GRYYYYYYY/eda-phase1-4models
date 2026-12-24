import subprocess
import time
import uuid
import sys
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def run_and_observe(args, log, name, out, cwd=None):
    """Read the active Docker writable layer from outside the container."""
    import re

    trial = out / name
    iso = trial / "isolation.json"
    with subprocess.Popen(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT) as p:
        observed = False
        while p.poll() is None:
            if not observed and iso.is_file():
                try:
                    identity = json.loads(iso.read_text())
                    cid = identity["container_id"]
                    if not re.fullmatch("[a-f0-9]{64}", cid):
                        raise ValueError("invalid container")
                    cmd = [
                        "docker",
                        "inspect",
                        "-f",
                        "{{.GraphDriver.Data.UpperDir}}",
                        cid,
                    ]
                    upper = subprocess.check_output(cmd, timeout=15, text=True).strip()
                    if not upper.startswith("/var/lib/docker/overlay2/"):
                        raise ValueError("unexpected upper path")
                    stat = os.statvfs(upper)
                    info = dict(
                        container=cid,
                        bytes=stat.f_blocks * stat.f_frsize,
                        filesystem="xfs",
                        method="statvfs on Docker upperdir",
                    )
                    with (out / (name + ".storage")).open("x") as f:
                        json.dump(info, f)
                    print(name, "storage_bytes", info["bytes"])
                    observed = True
                    os.sync()
                except (ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
                    print(name, "storage observation unavailable", type(e).__name__)
                    observed = True
            time.sleep(1)
        return p.returncode


if __name__ == "__main__":
    out = Path("/out/trials")
    out.mkdir(exist_ok=True)
    mode = next(
        a[5:]
        for a in Path("/proc/cmdline").read_text().split()
        if a.startswith("mode=")
    )
    for d in ["gcd", "axis-arb-mux", "dds", "i2c"]:
        if mode not in (d, "all", d + "-oracle") and not (
            mode == "rest" and d != "gcd"
        ):
            continue
        for check in ("noop", "oracle"):
            if mode == d + "-oracle" and check == "noop":
                continue
            name = f"{d}-{check}-{uuid.uuid4().hex[:12]}"
            args = [
                sys.executable,
                "-m",
                "ic_atlas_harbor.digital.runner",
                "--task",
                "tasks/spec2gds/digital/" + d,
                "--trials-dir",
                str(out),
                "--trial-name",
                name,
                "--check",
                check,
            ]
            start = time.monotonic()
            meta = dict(
                design=d,
                check=check,
                trial=name,
                start=datetime.now(timezone.utc).isoformat(),
                argv=args,
                runtime="Docker in UML",
            )
            print(name, "start", meta["start"])
            with (out / (name + ".log")).open("xb") as log:
                code = run_and_observe(args, log, name, out)
            meta.update(seconds=round(time.monotonic() - start, 3), exit=code)
            with (out / (name + ".json")).open("x") as file:
                json.dump(meta, file, indent=2)
            os.sync()
            print(name, code, meta["seconds"])
            subprocess.run(["tail", "-n", "25", str(out / (name + ".log"))])
            if code:
                sys.exit(code)
