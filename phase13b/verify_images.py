"""Join the three trial manifests to the active engine's content-addressed image layers."""

import json
import sys
from pathlib import Path

from runtime import docker, load, provenance, ready

state = Path(sys.argv[1])
image = ready(state)
attempts = state.parent / "bundle/phase1_4models/raw/attempts"
images = {"built": image}
for case in ("normal", "truncated"):
    p = attempts / (state / (case + ".attempt")).read_text().strip()
    images[case] = load(p / "trial/isolation.json")["actual_image_id"]
images["noop"] = load(next((state / "empty").glob("gcd-noop-*/isolation.json")))["actual_image_id"]
rows = {k: provenance.digest_layers(v, docker) for k, v in images.items()}
assert all(x["rootfs"] == load(state / "build2.json")["rootfs"] for x in rows.values())
with (state / "trial-images.json").open("x") as f:
    json.dump(rows, f, indent=2)
print("TRIAL_IMAGES_MATCH", len(rows), rows["built"]["layers"])
