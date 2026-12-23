"""Offline evidence indexes only. Never export reference payloads."""

from pathlib import Path
import json, hashlib, gzip


def digest(f):
    with f.open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def group(root, files):
    records = {
        str(f.relative_to(root)): digest(f)
        for f in sorted(files)
        if f.is_file()
        and not f.is_symlink()
        and f.resolve().is_relative_to(root.resolve())
    }
    if not records:
        return None
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def snapshot(p):
    v = p / "verifier"
    a = v / "artifacts"
    d = a / "delivered"
    g = a / "graded_final"
    m = json.loads((g / "MANIFEST.json").read_bytes())
    odb = None
    for x in m["files"]:
        if x["path"] != "6_final.odb":
            continue
        if x["stored_as"] not in ("6_final.odb", "6_final.odb.gz"):
            raise ValueError("unexpected ODB path")
        f = g / x["stored_as"]
        if f.is_symlink():
            raise ValueError("symlink")
        with (gzip.open if f.suffix == ".gz" else open)(f, "rb") as stream:
            odb = hashlib.file_digest(stream, "sha256").hexdigest()
        if odb != x["sha256"]:
            raise ValueError("artifact digest mismatch")
    corner = (
        Path(m["source_dirs"].get("endorse") or "").name.removeprefix("corner_") or None
    )
    return dict(
        trial=p.name,
        rtl=group(d, (d / "src").rglob("*")),
        flow=group(d, (d / "flow").rglob("*")),
        sdc=group(d, d.rglob("*.sdc")),
        corner=corner,
        tool=m["tool_versions"],
        odb=odb,
        report=digest(v / "rubric_result.json"),
        stamps=digest(v / "stamps.jsonl") if (v / "stamps.jsonl").exists() else None,
    )


if __name__ == "__main__":
    for p in sorted(Path("raw/supplemental").glob("*/meta.json")):
        record = snapshot(p.parent)
        assert record["odb"] == json.loads(p.read_bytes())["final_sha256"]
        print(json.dumps(record))
