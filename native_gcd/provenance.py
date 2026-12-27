"""Extract host capabilities and preflight receipts without paths or account data."""

import hashlib
import json
import re
from pathlib import Path


def digest_layers(image, docker):
    layers = json.loads(docker("image", "inspect", "--format", "{{json .RootFS.Layers}}", image))
    assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", layer) for layer in layers)
    return dict(
        id=image, layers=len(layers), rootfs=hashlib.sha256(json.dumps(layers).encode()).hexdigest()
    )


def record_layers(out, docker):
    seen = {}
    for row in (out / "timing.jsonl").read_text().splitlines():
        image = json.loads(row).get("image")
        if image and image not in seen:
            seen[image] = digest_layers(image, docker)
    assert len({r["rootfs"] for r in seen.values()}) == 1
    (out.parent / "fingerprint.log").write_text(
        "".join(json.dumps(r) + "\n" for r in seen.values())
    )


def read(path):
    return json.loads(path.read_bytes())


def layer_seconds(f):
    log = f.read_text(errors="replace")
    hits = re.findall(r"^#\d+ exporting layers ([\d.]+)s done", log, re.M)
    return float(hits[-1]) if hits else None


def checks(log):
    return [
        int(line)
        for line in re.findall(r'PREFLIGHT_OK ([123]) .*"checked_uid": 2000, "passed": true', log)
    ]


def capture(d):
    from controls import gcd_guard

    base = d / "native2"
    before = read(
        d / "native-probe.json" if (d / "native-probe.json").is_file() else base / "before.json"
    )
    engine = read(base / "engine.json")
    native = {
        k: engine[k]
        for k in (
            "kernel",
            "machine",
            "version",
            "compose",
            "buildx",
            "builder",
            "data_fs",
            "cgroup_rw",
        )
    }
    native["docker"] = {k: v for k, v in engine["engine"].items() if k != "DockerRootDir"}
    native["initial"] = {
        "commands": {key: bool(val) for key, val in before["commands"].items()},
        "local_socket": before["local_socket"],
        "cgroup": {
            k: v
            for k, v in before["cgroups"].items()
            if k not in ["memory.current", "cpuset.cpus.effective"]
        },
    }
    native["cold_layer_export_s"] = layer_seconds(base / "series/build-1.log")
    native["checked_uid_2000"] = checks((base / "experiment.log").read_text())
    assert native["checked_uid_2000"] == [1, 2, 3]
    fp = base / "fingerprint.log"
    if fp.exists():
        rows = [json.loads(line) for line in fp.read_text().splitlines()]
        assert rows and len(set(r["rootfs"] for r in rows)) == 1
        for r in rows:
            assert set(r) == {"id", "rootfs", "layers"} and type(r["layers"]) == int
            assert re.fullmatch("sha256:[0-9a-f]{64}", r["id"]) and re.fullmatch(
                "[0-9a-f]{64}", r["rootfs"]
            )
        native["layer_fingerprints"] = rows
    ext = base / "resources.log"
    if ext.exists():
        log = ext.read_text()
        native["xfs_quota_disabled"] = "# CONFIG_XFS_QUOTA is not set" in log
        native["overlay_redirect_enabled"] = "CONFIG_OVERLAY_FS_REDIRECT_DIR=y" in log
        native["dockerd_elf_x86_64"] = bool(
            re.search("daemon machine +62", log) and "daemon magic  7f 45 4c 46" in log
        )
    host = d / "native1/provenance.log"
    if host.exists():
        text = host.read_text()
        native["kvm_guest"] = bool(
            re.search("Hypervisor vendor: +KVM", text) and "kvm-clock" in text.splitlines()
        )
    tcg = {
        "cold_layer_export_s": layer_seconds(d / "micro/trial1/raw/run/build-1.log"),
        "boots": {},
    }
    for path in sorted(d.glob("*/trial*/console.log")):
        group = path.parents[1].name
        if group not in ["baseline", "micro", "recovery"]:
            continue
        text = path.read_text(errors="replace")
        assert "xfs " in text and "prjquota" in text
        rows = {}
        for label in [
            "Kernel Version",
            "CPUs",
            "Total Memory",
            "Server Version",
            "Storage Driver",
            "Backing Filesystem",
            "Cgroup Driver",
            "Cgroup Version",
            "Native Overlay Diff",
        ]:
            val = re.search(r"^ +" + label + r": ([\w.\-]+) *$", text, re.M)
            assert val, label
            rows[label] = val[1]
        rows.update(
            redirect_dir="overlay.redirect_dir=Y" in text,
            prjquota=True,
            checked_uid_2000=checks(text),
        )
        tcg["boots"][group + "/" + path.parent.name] = rows
    return {
        "native": native,
        "tcg": tcg,
        "spec_sha256": gcd_guard.INPUTS,
        "patched_dockerfile_sha256": hashlib.sha256(
            (base / "series/work/gcd/environment/Dockerfile").read_bytes()
        ).hexdigest(),
        "task_sha256": (Path(__file__).parent / "task.sha256").read_text().split()[0],
    }
