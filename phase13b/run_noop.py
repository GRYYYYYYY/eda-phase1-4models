import os
import sys
from pathlib import Path

from runtime import identity, ready

state = Path(sys.argv[1])
img = ready(state)
import controls

task = state / "series/work/gcd"
identity.check(task)
os.environ.update(
    PYTHONPATH=str(state / "series/atlas/adapters"),
    LITELLM_LOCAL_MODEL_COST_MAP="True",
    PYTHONDONTWRITEBYTECODE="1",
)
out = state / "empty"
out.mkdir(mode=0o700)
controls.control(out, task, 1, "noop")
print("EMPTY_VERIFIED")
