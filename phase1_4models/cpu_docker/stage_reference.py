"""Restore tracked read/execute modes only inside the private reference inputs."""

from pathlib import Path
import hashlib
import subprocess
import sys


def main():
    dest = Path(sys.argv[1]).resolve()
    here = Path(__file__).resolve().parent
    work = Path((here / "tools/work").read_text().strip()).resolve()
    assert __debug__ and dest.parent == work and dest.name.startswith("staging.")
    stage(dest, ["gcd", "axis-arb-mux", "dds", "i2c"])


def stage(dest, designs):
    here = Path(__file__).resolve().parent
    assert (
        __debug__
        and dest.name.startswith("staging.")
        and dest.stat().st_mode & 0o077 == 0
    )
    assert set(designs) <= {"gcd", "axis-arb-mux", "dds", "i2c"}
    commit = "f3bbecdc3f7805ac51711cc6afc59c52d3067754"
    for design in designs:
        path = Path("tasks/spec2gds/digital") / design / "solution"
        folder = dest / "atlas" / path
        tracked = subprocess.check_output(
            [
                "git",
                "-C",
                str(here.parent / "atlas"),
                "ls-tree",
                "-rz",
                commit,
                "--",
                str(path),
            ]
        )
        files = {}
        for row in tracked.rstrip(b"\0").split(b"\0"):
            attrs, name = row.decode().split("\t", 1)
            mode, kind, oid = attrs.split()
            assert kind == "blob" and mode in ("100644", "100755")
            files[dest / "atlas" / name] = (int(mode[-3:], 8), oid)
        paths = list(folder.rglob("*"))
        assert all(not p.is_symlink() for p in paths)
        assert set(files) == {p for p in paths if p.is_file()}
        for p in [folder] + paths:
            if p.is_dir():
                p.chmod(0o755)
            else:
                mode, oid = files[p]
                data = p.read_bytes()
                assert (
                    hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
                    == oid
                )
                p.chmod(mode)
        assert (folder / "solve.sh").stat().st_mode & 0o777 == 0o755
        print(design, len(files), "reference files verified, Git modes restored")


if __name__ == "__main__":
    main()
