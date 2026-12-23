import sys, uuid, subprocess, time, json
from pathlib import Path
from datetime import datetime, timezone

from core import verify

verify()
root = Path(__file__).resolve().parent
out = root / "raw/calibration"
out.mkdir(parents=True, exist_ok=True)
for d in ("gcd", "axis-arb-mux", "dds", "i2c"):
    for check in ("noop", "oracle"):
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
        stamp = time.monotonic()
        meta = dict(
            design=d,
            check=check,
            trial=name,
            start=datetime.now(timezone.utc).isoformat(),
            argv=args,
        )
        with (out / (name + ".log")).open("xb") as log:
            status = subprocess.run(
                args, cwd=root / "atlas", stdout=log, stderr=subprocess.STDOUT
            ).returncode
        meta.update(seconds=round(time.monotonic() - stamp, 3), exit=status)
        (out / (name + ".json")).write_text(json.dumps(meta, indent=2))
        print(name, status, flush=True)
