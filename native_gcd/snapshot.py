"""Freeze a local, data-only B copy for the isolated OpenROAD readback test."""

import base64
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path, PurePosixPath


def sha(b):
    return hashlib.sha256(b).hexdigest()


def freeze(src, dest):
    assert __debug__
    src = Path(src).resolve()
    dest = Path(dest).resolve()
    assert not dest.is_relative_to(src)
    checks = {
        name: digest
        for digest, name in (
            s.split("  ", 1) for s in (src / "FINAL_SHA256SUMS").read_text().splitlines()
        )
    }

    def get(rel):
        f = src / rel
        assert f.resolve().is_relative_to(src) and f.is_file() and not f.is_symlink()
        data = f.read_bytes()
        assert sha(data) == checks[rel], rel
        return data

    meta = json.loads(get("workspace.json"))
    assert (
        meta["same_app_on_exit"]
        and not meta["official"]
        and meta["training_use"] == "evaluation_only"
    )
    a = get("extracted/work.point")
    b = get("overlay/source.json")
    assert sha(a) == meta["app_sha256"] and sha(b) == meta["temporary_source_sha256"]
    assert a == get("from-disk/work.point")
    assert json.loads(get("extracted/index.json"))["point"] == sha(a)
    assert not json.loads(get("B/budget.json"))["pending_requests"]
    dest.mkdir(mode=0o700)
    files = {}
    with tarfile.open(dest / "workspace.tar", "x") as tar:
        for group, members, expected, prefix, count in [
            ("app", json.loads(a)["files"], meta["app"], "app/", 21),
            ("temporary", json.loads(b)["temporary"], meta["temporary_on_restore"], "", 54),
        ]:
            assert len(members) == count and members.keys() == expected.keys()
            for name, encoded in sorted(members.items()):
                path = PurePosixPath(prefix + name)
                assert path.parts[0] == ("app" if prefix else "tmp") and len(path.parts) > 1
                assert ".." not in path.parts and str(path) == prefix + name
                data = base64.b64decode(encoded, validate=True)
                assert sha(data) == expected[name]
                files[str(path)] = sha(data)
                info = tarfile.TarInfo(str(path))
                info.uid = info.gid = 2000
                info.mode = 0o600
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    (dest / "manifest.json").write_text(
        json.dumps(
            dict(point=sha(a), files=files, archive=sha((dest / "workspace.tar").read_bytes())),
            indent=2,
        )
    )
    print(
        "Verified and copied",
        len(files),
        "members, including",
        sum(f.endswith(".odb") for f in files),
        "ODB files",
    )


if __name__ == "__main__":
    freeze(*sys.argv[1:])
