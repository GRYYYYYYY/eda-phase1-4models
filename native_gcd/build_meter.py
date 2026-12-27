"""Scope: the dedicated VM or DinD instance's cgroup, including the builder."""

from pathlib import Path


class Meter:
    root = Path("/sys/fs/cgroup")

    def __init__(self):
        self.peak = self.n = 0
        self.before = self.sample()

    def sample(self):
        self.n += 1
        root = self.root
        cpu = dict(x.split() for x in (root / "cpu.stat").read_text().splitlines())
        mem = dict(x.split() for x in (root / "memory.stat").read_text().splitlines())
        # Anonymous pages cover processes, not the shared filesystem cache.
        self.peak = max(self.peak, int(mem["anon"]))
        io = (root / "io.stat").read_text() if (root / "io.stat").is_file() else ""
        values = [p for line in io.splitlines() for p in line.split()[1:]]

        def total(key):
            return (
                sum(int(p.split("=")[1]) for p in values if p.startswith(key + "="))
                if values
                else None
            )

        return int(cpu["usage_usec"]), total("rbytes"), total("wbytes")

    def result(self):
        end = self.sample()
        diff = [
            b - a if a is not None and b is not None else None for a, b in zip(self.before, end)
        ]
        return dict(
            cpu_s=diff[0] / 1e6,
            peak_memory_B=self.peak,
            rbytes=diff[1],
            wbytes=diff[2],
            sample_count=self.n,
            method="instance_cgroup_anon",
        )
