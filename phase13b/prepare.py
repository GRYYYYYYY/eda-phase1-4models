import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_gcd"))
import controls
import identity
import native

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from native_gcd import provenance


def prepare(state, atlas):
    os.umask(0o077)
    assert __debug__ and os.environ["P13A_NATIVE"] == "1"
    p = native.verify_engine()
    out = state / "series"
    out.mkdir(mode=0o700, exist_ok=True)
    task = out / "work/gcd"
    if not task.exists():
        src = native.fetch_inputs(atlas, out / "atlas")
        controls.stage(src, task)
        for f in ("instruction.md", "task.toml"):
            (task / f).chmod(0o644)
    identity.check(task)
    daemon = controls.docker("info", "--format", "{{.ID}}")
    engine = hashlib.sha256((str(p) + daemon).encode()).hexdigest()
    tag = "p13b-native:gcd"
    for i in (1, 2):
        marker = state / f"build{i}.json"
        if marker.exists():
            data = controls.load(marker)
            assert data["engine"] == engine
        else:
            t0 = time.time()
            events = out / "timing.jsonl"
            recorded = (
                [
                    json.loads(line)
                    for line in events.read_text().splitlines()
                    if json.loads(line)["run"] == i
                ]
                if events.exists()
                else []
            )
            if recorded:
                assert len(recorded) == 1 and recorded[0]["stage"] == "build"
                image = recorded[0]["image"]
                assert image == controls.docker("image", "inspect", "--format", "{{.Id}}", tag)
                controls.preflight(image, i)
                t0 = None
                print("RECOVERED_BUILD", i)
            else:
                image = controls.build(out, task, tag, i)
            data = dict(
                engine=engine,
                start=t0,
                end=time.time(),
                **provenance.digest_layers(image, controls.docker),
            )
            marker.write_text(json.dumps(data))
    rows = [json.loads(t) for t in (out / "timing.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and rows[0]["cache_hits"] <= 1 and rows[1]["cache_hits"] >= 29
    assert rows[0]["image"] == rows[1]["image"] == data["id"]
    (state / "built").write_text(data["id"])
    print("IMAGE_VERIFIED")


if __name__ == "__main__":
    prepare(*(Path(x).resolve() for x in sys.argv[1:]))
