"""Extract exact, signed Docker Ubuntu packages without changing host packages."""

from pathlib import Path
import subprocess
import sys
import hashlib
import concurrent.futures

base = Path(__file__).resolve().parent / "tools/engine"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def fetch(target):
    name, version = target.split("@")
    assert name in (
        "docker-compose-plugin",
        "docker-ce",
        "docker-ce-cli",
        "docker-buildx-plugin",
    )
    candidates = []
    for block in (base / "Packages").read_text().split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in block.splitlines()
            if not line.startswith(" ") and ": " in line
        )
        if (
            fields.get("Package") == name
            and fields["Version"] == version + "-1~ubuntu.22.04~jammy"
        ):
            candidates.append(fields)
    (pkg,) = candidates
    out = base.parent / "versions" / target
    out.mkdir(parents=True, exist_ok=True)
    deb = out / "package.deb"
    if not deb.is_file() or sha(deb) != pkg["SHA256"]:
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--retry",
                "3",
                "https://download.docker.com/linux/ubuntu/" + pkg["Filename"],
                "-o",
                str(deb),
            ],
            check=True,
        )
    assert sha(deb) == pkg["SHA256"]
    subprocess.run(["dpkg-deb", "-x", str(deb), str(out)], check=True)
    print(target, pkg["SHA256"], flush=True)


if __name__ == "__main__":
    assert __debug__
    subprocess.run(
        ["gpgv", "--keyring", str(base / "docker.gpg"), str(base / "InRelease")],
        check=True,
    )
    signed = (base / "InRelease").read_text().splitlines()
    assert any(
        row.split()
        == [
            sha(base / "Packages"),
            str((base / "Packages").stat().st_size),
            "stable/binary-amd64/Packages",
        ]
        for row in signed
        if row.endswith("stable/binary-amd64/Packages")
    )
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, sys.argv[1:]))
