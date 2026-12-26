"""Offline evidence indexes only. Never export reference payloads."""

from pathlib import Path
import json, hashlib, gzip, re, zlib


class ArtifactError(ValueError):
    """Stable reason code for a review of the archive, independent of the grade."""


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


def checked_odb(folder, manifest):
    files = manifest.get("files")
    if not isinstance(files, list) or any(
        not isinstance(f, dict) or not isinstance(f.get("path"), str) for f in files
    ):
        raise ArtifactError("MANIFEST_INVALID")
    entries = [f for f in files if f["path"] == "6_final.odb"]
    if not entries:
        return None
    if len(entries) != 1:
        raise ArtifactError("MANIFEST_INVALID")
    entry = entries[0]
    if entry.get("stored_as") not in ("6_final.odb", "6_final.odb.gz"):
        raise ArtifactError("ODB_UNSAFE")
    if not isinstance(entry.get("sha256"), str) or not re.fullmatch(
        "[a-f0-9]{64}", entry["sha256"]
    ):
        raise ArtifactError("MANIFEST_INVALID")
    f = folder / entry["stored_as"]
    if f.is_symlink():
        raise ArtifactError("ODB_UNSAFE")
    if not f.is_file():
        raise ArtifactError("ODB_MISSING")
    try:
        with (gzip.open if f.suffix == ".gz" else open)(f, "rb") as stream:
            h = hashlib.sha256()
            size = 0
            for block in iter(lambda: stream.read(256 * 1024), b""):
                h.update(block)
                size += len(block)
            actual = h.hexdigest()
    except (OSError, EOFError, zlib.error) as exc:
        raise ArtifactError("ODB_UNREADABLE") from exc
    if actual != entry["sha256"]:
        raise ArtifactError("ODB_DIGEST_MISMATCH")
    if not size or entry.get("bytes", size) != size:
        raise ArtifactError("ODB_SIZE_MISMATCH")
    return actual


def snapshot(p):
    v = p / "verifier"
    a = v / "artifacts"
    d = a / "delivered"
    g = a / "graded_final"
    manifest = g / "MANIFEST.json"
    if any(f.is_symlink() for f in (v, a, g, manifest)):
        raise ArtifactError("MANIFEST_UNSAFE")
    if not manifest.is_file():
        raise ArtifactError("MANIFEST_MISSING")
    try:
        m = json.loads(manifest.read_bytes())
    except (OSError, ValueError) as exc:
        raise ArtifactError("MANIFEST_INVALID") from exc
    if (
        not isinstance(m, dict)
        or not isinstance(m.get("source_dirs", {}), dict)
        or not isinstance(m.get("source_dirs", {}).get("endorse") or "", str)
    ):
        raise ArtifactError("MANIFEST_INVALID")
    odb = checked_odb(g, m)
    checks = v / "final_checks.json"
    if odb and checks.is_file():
        try:
            if checks.is_symlink():
                raise ValueError
            bound = json.loads(checks.read_bytes()).get("input_odb_sha256")
        except (OSError, ValueError, AttributeError) as exc:
            raise ArtifactError("FINAL_CHECKS_INVALID") from exc
        if bound is not None and bound != odb:
            raise ArtifactError("FINAL_CHECKS_MISMATCH")
    sources = m.get("source_dirs") or {}
    corner = Path(sources.get("endorse") or "").name.removeprefix("corner_") or None
    return dict(
        trial=p.name,
        rtl=group(d, (d / "src").rglob("*")),
        flow=group(d, (d / "flow").rglob("*")),
        sdc=group(d, d.rglob("*.sdc")),
        corner=corner,
        tool=m.get("tool_versions"),
        odb=odb,
        report=digest(v / "rubric_result.json"),
        stamps=digest(v / "stamps.jsonl") if (v / "stamps.jsonl").exists() else None,
    )


if __name__ == "__main__":
    for p in sorted(Path("raw/supplemental").glob("*/meta.json")):
        record = snapshot(p.parent)
        assert record["odb"] == json.loads(p.read_bytes())["final_sha256"]
        print(json.dumps(record))
