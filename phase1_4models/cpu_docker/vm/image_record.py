"""Read the two trusted Docker image configs locally. Persist only digests."""

import hashlib
import json
from pathlib import Path
import re


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def record(data, image):
    assert "sha256:" + hashlib.sha256(data).hexdigest() == image
    doc = json.loads(data)
    config = doc["config"]
    return (
        dict(
            image=image,
            fields={k: digest(v) for k, v in doc.items()},
            layers=doc["rootfs"]["diff_ids"],
            history=[
                digest({k: v for k, v in item.items() if k != "created"})
                for item in doc["history"]
            ],
        ),
        dict(
            image=image,
            fields={k: digest(v) for k, v in config.items()},
            labels={k: digest(v) for k, v in config["Labels"].items()},
        ),
    )


def equivalent(rows, folder):
    """Only the exact trial-specific project label may differ."""
    normalized = []
    for row in rows:
        image = row["image_id"]
        assert re.fullmatch("sha256:[0-9a-f]{64}", image)
        meta, cfg = [
            json.loads((folder / f"{kind}-{image[7:17]}.json").read_text())
            for kind in ("image", "cfg")
        ]
        assert meta.pop("image") == cfg.pop("image") == image
        assert meta["fields"].pop("config") and cfg["fields"].pop("Labels")
        assert cfg["labels"].pop("com.docker.compose.project") == digest(
            row["trial"] + "__env"
        )
        assert meta["layers"] and meta["history"]
        normalized.append((meta, cfg))
    assert len(normalized) == 2 and normalized[0] == normalized[1]
    return len(normalized[0][0]["layers"])


if __name__ == "__main__":
    for f in Path("/out/trials").glob("gcd-*/isolation.json"):
        image = json.loads(f.read_text())["actual_image_id"]
        assert re.fullmatch("sha256:[0-9a-f]{64}", image)
        src = Path("/var/lib/docker/image/overlay2/imagedb/content/sha256") / image[7:]
        for kind, data in zip(("image", "cfg"), record(src.read_bytes(), image)):
            dest = Path("/out") / f"{kind}-{image[7:17]}.json"
            with dest.open("x") as file:
                json.dump(data, file, indent=2)
