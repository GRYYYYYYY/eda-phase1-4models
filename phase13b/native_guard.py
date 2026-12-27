"""Read the actual solver context, with hashes constrained by the calibration lock."""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1_4models"))
import gcd_guard


def guard_inputs(engine):
    root = engine / "series/work/gcd/environment"
    digests = {
        p: hashlib.sha256((root / "spec" / p).read_bytes()).hexdigest() for p in gcd_guard.INPUTS
    }
    assert digests == gcd_guard.INPUTS
    assert "RUN chmod 0555 /app/spec" in (root / "Dockerfile").read_text()
    return digests
