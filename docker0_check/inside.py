"""Runs as solver UID in an unmounted, networkless test container. Never emits file contents."""

import hashlib
import os
import sys
import subprocess as sp
import json
from pathlib import Path


def emit(**v):
    print(json.dumps(v), flush=True)


assert os.getuid() == 2000 and os.listdir("/sys/class/net") == ["lo"]
q = json.loads(sys.argv[1])
if "files" in q:
    spec = Path("/app/spec")
    item = {}
    for f, expected in q["files"].items():
        try:
            data = (spec / f).read_bytes()
            item[f] = dict(
                read=True,
                sha_match=hashlib.sha256(data).hexdigest() == expected,
                mode=oct((spec / f).stat().st_mode & 0o777),
                writable=os.access(spec / f, os.W_OK),
            )
        except PermissionError:
            item[f] = dict(read=False, reason="EACCES")
    info = dict(
        uid=os.getuid(),
        mode=oct(spec.stat().st_mode & 0o777),
        owner=spec.stat().st_uid,
        searchable=os.access(spec, os.X_OK),
        writable=os.access(spec, os.W_OK),
        files=item,
        workdir_write=all(
            os.access("/app/" + name, os.W_OK | os.X_OK)
            for name in ("src", "flow", "tb", "out")
        ),
        hidden_denied=all(
            not os.access(p, os.R_OK)
            for p in ["/tests", "/solution", "/auth", "/inputs", "/var/run/docker.sock"]
        ),
        spec_names=set(os.listdir(spec)) == set(q["files"]),
    )
    if q.get("tools"):

        def run(s):
            r = sp.run(["bash", "-c", s], capture_output=True)
            return r.returncode == 0

        info["toolchain"] = {}
        for t in ("openroad", "yosys", "iverilog", "vvp", "klayout"):
            info["toolchain"][t] = dict(
                bare=run("command -v " + t),
                after_env=run(
                    "source /OpenROAD-flow-scripts/env.sh >/dev/null 2>&1; command -v "
                    + t
                ),
            )
        for t in ("openroad", "yosys"):
            info["toolchain"][t]["version_runs"] = run(
                "source /OpenROAD-flow-scripts/env.sh >/dev/null 2>&1; "
                + t
                + (" -version" if t == "openroad" else " -V")
            )
        info["official_selfcheck"] = run(
            "python3 -I /etc/ic_atlas/check_agent_environment.py"
        )
    emit(**info)
