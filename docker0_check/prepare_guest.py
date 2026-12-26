"""Print the offline guest's params.json. Does not contact Docker or any service."""
import argparse
import json
from pathlib import Path
import re
import uuid

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("permissions", "runtime", "build"))
    parser.add_argument("--image", help="full ID of your locally built, unmodified GCD image")
    args = parser.parse_args()
    config = json.loads((ROOT / "inputs.json").read_bytes())
    if args.image is not None:
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", args.image):
            parser.error("expected sha256: followed by 64 lowercase hexadecimal digits")
        config["image"] = args.image
    if args.mode != "permissions":
        design = ROOT / "atlas_gcd_integration" / "design"
        files = ["gcd.v", "tb.sv", "steps.sh", "synth.tcl", "floorplan.tcl", "readback.tcl"]
        config["design"] = {name: (design / name).read_text() for name in files}
        config["variant"] = args.mode
        config["id"] = uuid.uuid4().hex[:8]
    print(json.dumps(config, indent=2))


if __name__ == "__main__":
    main()
