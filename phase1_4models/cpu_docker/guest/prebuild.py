"""Populate BuildKit's cache. Only environment files enter the build contexts."""

from pathlib import Path
import subprocess
import json
import time

for design in ("gcd", "axis-arb-mux", "dds", "i2c"):
    cfg = {
        "services": {
            "main": {
                "image": "p1-prebuild-" + design + ":local",
                "network_mode": "none",
                "build": {
                    "context": str(
                        Path("/inputs/atlas/tasks/spec2gds/digital")
                        / design
                        / "environment"
                    ),
                    "network": "none",
                },
            }
        }
    }
    f = Path("/tmp/prebuild.json")
    f.write_text(json.dumps(cfg))
    start = time.monotonic()
    print("BUILD", design, flush=True)
    command = [
        "docker",
        "compose",
        "-p",
        "prebuild",
        "-f",
        str(f),
        "--progress",
        "plain",
        "build",
    ]
    with open("/out/" + design + "-build.log", "xb") as out:
        status = subprocess.run(command, stdout=out, stderr=subprocess.STDOUT)
    subprocess.run(["tail", "-n", "12", "/out/" + design + "-build.log"])
    status.check_returncode()
    print("CACHED", design, round(time.monotonic() - start, 3), flush=True)
