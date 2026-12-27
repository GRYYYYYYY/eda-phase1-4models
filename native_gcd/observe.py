"""Collect process provenance only inside the current trial cgroup. No command lines."""

import os
import platform
from pathlib import Path


def sample(cg, seen, report):
    try:
        for line in (cg / "cgroup.procs").read_text().splitlines():
            proc = Path("/proc") / str(int(line))
            name = (proc / "comm").read_text().strip()
            if name not in [
                "openroad",
                "klayout",
                "yosys",
                "vvp",
                "iverilog",
                "verilator",
                "sta",
            ] and not name.startswith("qemu"):
                continue
            exe = proc / "exe"
            path = Path(os.readlink(exe)).name
            if path in seen:
                continue
            with exe.open("rb") as f:
                head = f.read(20)
            arch = int.from_bytes(head[18:20], "little") if head.startswith(b"\x7fELF") else 0
            boot = Path("proc/sys/kernel/random/boot_id")
            same = (proc / "root" / boot).read_bytes() == (Path("/") / boot).read_bytes()
            row = dict(
                process=name,
                exe=path,
                elf_machine=arch,
                same_kernel=same,
                arch=platform.machine(),
                runtime="container"
                if os.readlink(proc / "ns/pid") != os.readlink("/proc/self/ns/pid")
                else "host",
            )
            report(row)
            assert not name.startswith("qemu") and not path.startswith("qemu")
            assert same and arch == 62 and row["runtime"] == "container"
            if (
                name == path
                and (proc / "comm").read_text().strip() == path
                and Path(os.readlink(exe)).name == path
            ):
                seen.add(path)
    except (OSError, ValueError):
        return
