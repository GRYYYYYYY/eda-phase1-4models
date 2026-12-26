"""Make an idle single-container overlay2 pool independent of existing image bytes."""

import os
import subprocess as sp
from pathlib import Path

from controls import docker, say


def split():
    p = Path(os.environ["DOCKER_CONFIG"]).parent
    assert p.parent == Path("/tmp") and p.name.startswith("p13a-dind-")
    data = p / "store/docker"
    assert docker("info", "--format", "{{.DockerRootDir}}") == str(data)
    assert docker("ps", "-aq") == ""
    assert os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt")
    path = data / "overlay2"
    base = p / "image-pool"

    def run(*args):
        sp.run(args, check=True)

    if not base.exists():
        # Keep image layer data outside the writable limit. The engine is private,
        # idle and disposable. Only mounts inside its private namespace are changed.
        assert not any((d / "merged").is_mount() for d in path.iterdir() if d.is_dir())
        base.mkdir(mode=0o700)
        run("mount", "--bind", path, base)
        run("mount", "--make-private", base)
        assert (base / "l").is_dir()
        run("mount", "-t", "tmpfs", "-o", "size=30G,mode=700", "tmpfs", path)
        assert path.stat().st_dev != base.stat().st_dev
        for src in sorted(base.iterdir()):
            dst = path / src.name
            assert not src.is_symlink()
            if src.is_dir():
                dst.mkdir(mode=0o700)
            else:
                assert src.is_file()
                dst.touch()
            run("mount", "--bind", src, dst)
        assert set(x.name for x in path.iterdir()) == set(x.name for x in base.iterdir())
    assert path.stat().st_dev != base.stat().st_dev and (path / "l").is_dir()
    usage = os.statvfs(path)
    say("SEPARATE_POOL", usage.f_blocks * usage.f_frsize, usage.f_bavail * usage.f_frsize)
    assert usage.f_blocks * usage.f_frsize == 30 * 2**30
    assert usage.f_bavail * usage.f_frsize >= 30 * 2**30 - 2**20
