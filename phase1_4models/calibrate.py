import sys, uuid, subprocess, time, json
from pathlib import Path
from datetime import datetime, timezone

from core import verify, plan
from platform_check import platform_id, calibration_ok
from cpu_docker.guest.controls import run_and_observe
from cpu_docker.stage_reference import stage
import shutil, tempfile
import argparse

parser = argparse.ArgumentParser()
parser.add_argument("--design", choices=plan.DESIGNS)
args = parser.parse_args()
verify()
try:
    target = platform_id()
except (OSError, ValueError, subprocess.SubprocessError):
    raise SystemExit("BLOCKED_BRIDGE: no usable local Docker target") from None
root = Path(__file__).resolve().parent
out = root / "raw/calibration"
out.mkdir(parents=True, exist_ok=True)
for d in [args.design] if args.design else plan.DESIGNS:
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
            target=target,
            commit=plan.PIN,
            design=d,
            check=check,
            trial=name,
            start=datetime.now(timezone.utc).isoformat(),
            argv=args,
        )
        with (
            tempfile.TemporaryDirectory(prefix="staging.") as scratch,
            (out / (name + ".log")).open("xb") as log,
        ):
            local = Path(scratch) / "atlas"
            task = Path("tasks/spec2gds/digital") / d
            shutil.copytree(root / "atlas" / task, local / task, symlinks=True)
            stage(Path(scratch), [d])
            status = run_and_observe(args, log, name, out, cwd=local)
        meta.update(seconds=round(time.monotonic() - stamp, 3), exit=status)
        (out / (name + ".json")).write_text(json.dumps(meta, indent=2))
        print(name, status, flush=True)
    if d == "gcd" and not calibration_ok():
        raise SystemExit("GCD calibration rejected, preserve raw evidence")
