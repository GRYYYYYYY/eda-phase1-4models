"""Read-only inspection of the designated native Docker notebook."""

import json
import os
import platform
import shutil
import subprocess as sp
from pathlib import Path


def run(*cmd):
    try:
        proc = sp.run(cmd, text=True, capture_output=True, timeout=18)
        if proc.returncode:
            return "rc=%d %s" % (
                proc.returncode,
                proc.stderr.splitlines()[-1][:180] if proc.stderr else "",
            )
        return proc.stdout.strip()
    except (OSError, sp.TimeoutExpired) as error:
        return type(error).__name__


def item(p):
    try:
        return Path(p).read_text().strip()
    except OSError:
        return None


def inspect():
    root = Path("/sys/fs/cgroup")
    files = [
        "cpu.max",
        "memory.max",
        "memory.current",
        "pids.max",
        "cgroup.controllers",
        "cgroup.subtree_control",
        "cpuset.cpus.effective",
        "io.max",
    ]
    r = dict(
        machine=platform.machine(),
        kernel=platform.release(),
        uid=os.geteuid(),
        cgroups={k: item(root / k) for k in files},
        cpus=len(os.sched_getaffinity(0)),
        caps=[
            s
            for s in item("/proc/self/status").splitlines()
            if s.startswith(("CapEff:", "NoNewPrivs:", "Seccomp:"))
        ],
        commands={
            k: shutil.which(k)
            for k in [
                "docker",
                "dockerd",
                "containerd",
                "runc",
                "unshare",
                "fuse-overlayfs",
                "xfs_quota",
                "mkfs.xfs",
                "buildctl",
                "python3",
            ]
        },
        local_socket=Path("/var/run/docker.sock").is_socket(),
        cgroup_rw=os.access(root, os.W_OK),
        dind_processes=[],
        tmp_free_GiB=shutil.disk_usage("/tmp").free // 2**30,
        tmp_fs=run("stat", "-f", "-c", "%T", "/tmp"),
    )
    for p in Path("/proc").glob("[0-9]*"):
        comm = item(p / "comm")
        if comm in ["dockerd", "containerd", "buildkitd"] or (comm or "").startswith("qemu"):
            r["dind_processes"].append(comm)
    r["version"] = run(
        "docker", "version", "--format", "{{.Client.Version}} {{.Server.Version}} {{.Server.Arch}}"
    )
    r["compose"] = run("docker", "compose", "version")
    r["buildx"] = run("docker", "buildx", "version")
    info = run("docker", "info", "--format", "{{json .}}")
    if info.startswith("{"):
        raw = json.loads(info)
        r["engine"] = {
            k: raw.get(k)
            for k in [
                "Driver",
                "DriverStatus",
                "CgroupDriver",
                "CgroupVersion",
                "DockerRootDir",
                "NCPU",
                "MemTotal",
                "CPUSet",
                "CpuCfsQuota",
                "MemoryLimit",
                "PidsLimit",
                "SecurityOptions",
                "ContainersRunning",
                "Images",
                "ServerVersion",
                "Architecture",
            ]
        }
        data = r["engine"]["DockerRootDir"]
        r["data_fs"] = run("findmnt", "-n", "-o", "FSTYPE", "-T", data)
        r["data_quota_options"] = [
            s
            for s in run("findmnt", "-n", "-o", "OPTIONS", "-T", data).split(",")
            if s in ("pquota", "prjquota", "usrquota", "noquota")
        ]
        r["builder"] = [
            s.strip()
            for s in run("docker", "buildx", "inspect").splitlines()
            if s.strip().startswith(("Driver:", "Status:", "BuildKit version:"))
        ]
    else:
        r["engine_error"] = info[:180]
    return r


if __name__ == "__main__":
    print(json.dumps(inspect(), indent=2))
