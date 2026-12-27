"""Publish only scalar timing events and allowed verification markers."""

import json
import math
import re
import statistics
import sys
from pathlib import Path

import telemetry

HERE = Path(__file__).resolve().parent
PUBLIC = HERE / "measurements"
KEYS = set(
    "run kind stage io_source rchar wchar read_bytes write_bytes wall_s cpu_s peak_memory_B exit ok method in_blocks out_blocks rbytes wbytes sample_count span_s image cache_hits agent_cpu_s checkpoints layer_B odb otq qualified quality task_passed observations violations files import_error members continued archive bytes".split()
)
FLOW = "rtl synth place cts route sta gds checkpoint_save checkpoint_restore tcl_odb plain_odb python_odb checksums".split()
B = "b_save b_restore b_archive read_b plain_odb odb_builtin_b continue_b reload_b read_routed_b verified".split()
CONTROL = "environment_setup agent_execution verifier trial".split()
NAMES = dict(
    docker="镜像构建",
    rtl="RTL 仿真",
    synth="逻辑综合",
    place="布局",
    cts="CTS",
    route="布线",
    sta="STA",
    gds="GDS 导出",
    checkpoint_save="打包保存",
    checkpoint_restore="解包恢复",
    tcl_odb="Tcl 重读",
    python_odb="内置 Python 重读",
    plain_odb="普通 Python 导入",
    environment_setup="环境准备",
    agent_execution="交付",
    verifier="官方验收",
    trial="Harbor 全程",
    b_save="打包 B 的 75 项",
    b_restore="恢复 B 的 75 项",
    read_b="Tcl 读 GRT",
    odb_builtin_b="内置 Python 读 GRT",
    continue_b="继续分析和写库",
    reload_b="重读新库",
    read_routed_b="读临时布线库",
    build="BuildKit 构建",
)


def read(f):
    for line in f.read_text().splitlines():
        row = json.loads(line)
        assert not (set(row) - KEYS), set(row) - KEYS
        yield row


def validate(rows, label):
    mapped = {}
    groups = {"docker": ["build"], "flow": FLOW, "noop": CONTROL, "oracle": CONTROL}
    groups["recovery"] = B
    for row in rows:
        cat, stage, i = row["kind"], row["stage"], row["run"]
        assert cat in groups and stage in groups[cat] and 1 <= i <= 3
        assert (cat, stage, i) not in mapped
        mapped[cat, stage, i] = row
        if stage == "checksums":
            assert set(row["files"]) == {"route.odb", "route.gds", "gates.v"}
            continue
        if stage == "b_archive":
            assert row["members"] == 75 and row["bytes"] == 13486080
            assert (
                row["archive"] == "39a2cdd66421a132544d31a11df871ecba81016d7a37deb398abeb11d8b04c38"
            )
            continue
        if stage == "verified":
            assert row["members"] == 75 and re.fullmatch("[a-f0-9]{64}", row["continued"])
            continue
        assert row["wall_s"] > 0 and math.isfinite(row["wall_s"])
        assert row["cpu_s"] >= 0 and math.isfinite(row["cpu_s"]) and row["peak_memory_B"] > 0
        for key in ("rbytes", "wbytes", "rchar", "wchar", "in_blocks", "out_blocks"):
            if row.get(key) is not None:
                assert type(row[key]) is int and row[key] >= 0
        if cat in ("flow", "recovery"):
            if stage == "plain_odb":
                assert row["import_error"] and not row["ok"]
            else:
                assert row["ok"] and row["exit"] == 0, row
            if stage == "route":
                assert row["violations"] == 0
            assert all(
                t.startswith(
                    (
                        "PASS transactions=128",
                        "TCL_ODB_OK gcd",
                        "PY_ODB_OK gcd",
                        "worst slack",
                        "GDS_OK",
                    )
                )
                for t in row.get("observations", [])
            )
        if stage == "trial":
            truth = int(cat == "oracle")
            assert (
                row["qualified"] == bool(truth)
                and abs(row["quality"] - truth) < 0.001
                and row["checkpoints"] == truth
            )
            assert row["task_passed"] is False
            assert row["layer_B"] == 32212254720
            assert row["odb"] == (
                "b3a8f5d066c4f2b1d08978a6a35850bb204ed893160dbd4626067afbfa312cac"
                if truth
                else None
            )
    expected = {(cat, key, i) for cat in groups for key in groups[cat] for i in [1, 2, 3]}
    assert set(mapped) == expected, expected - set(mapped)
    return mapped


def runs(folder):
    # Skip early builds from the controls VM. The independent measurements VM
    # covers the full instance, including all builder processes.
    for group in ("baseline", "micro", "recovery"):
        for path in sorted((folder / group).glob("trial*/raw/run/timing.jsonl")):
            for r in read(path):
                if (
                    r["kind"]
                    in {
                        "baseline": ["oracle", "noop"],
                        "micro": ["docker", "flow"],
                        "recovery": ["recovery"],
                    }[group]
                ):
                    yield r


def publish(folder):
    import audit
    import provenance

    samples = []
    doc = audit.result(folder, samples)
    platform = provenance.capture(folder)
    # Keep the side study separate. Its input file modes differ from the TCG cache.
    diagnostic = (
        list(read(folder / "native1/series/timing.jsonl"))
        if (folder / "native1/series").is_dir()
        else []
    )
    if diagnostic:
        assert len([r for r in diagnostic if r["stage"] == "trial"]) == 6
        PUBLIC.mkdir(exist_ok=True)
        (PUBLIC / "diagnostic.jsonl").write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in diagnostic)
        )
    for label, rows in [
        ("tcg", list(runs(folder))),
        ("native", list(read(folder / "native2/series/timing.jsonl"))),
    ]:
        validate(rows, label)
        PUBLIC.mkdir(exist_ok=True)
        (PUBLIC / (label + ".jsonl")).write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
        )

    telemetry.save(PUBLIC / "telemetry.jsonl.gz", samples)
    (PUBLIC / "engine.json").write_text(json.dumps(platform, sort_keys=True, indent=2) + "\n")
    (PUBLIC / "audit.json").write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")


def crosscheck(data):
    import identity

    doc = json.loads((PUBLIC / "audit.json").read_bytes())
    from controls import gcd_guard

    proof = json.loads((PUBLIC / "engine.json").read_bytes())
    assert proof["spec_sha256"] == gcd_guard.INPUTS
    assert (
        proof["patched_dockerfile_sha256"]
        == "c8496b4082898f09f228da8efbdac8fea26734ffb5fac6b4f72fc2f63f6e6602"
    )
    assert proof["task_sha256"] == (HERE / "task.sha256").read_text().split()[0]
    native = proof["native"]
    assert native["machine"] == "x86_64" and native["cgroup_rw"]
    assert native["docker"]["CgroupVersion"] == "2" and native["docker"]["Driver"] == "overlay2"
    assert native["checked_uid_2000"] == [1, 2, 3]
    if "layer_fingerprints" in native:
        fps = native["layer_fingerprints"]
        assert len({r["rootfs"] for r in fps}) == 1
        assert {r["id"] for r in fps} == {
            row["image"] for row in data["native"].values() if "image" in row
        }
    for name in ("native", "tcg"):
        secs = proof[name]["cold_layer_export_s"]
        assert 0 < secs <= data[name]["docker", "build", 1]["wall_s"]
    assert all(
        p["process"] == p["exe"]
        and p["arch"] == "x86_64"
        and p["elf_machine"] == 62
        and p["same_kernel"]
        and p["runtime"] == "container"
        for p in doc["observed"]
    )
    assert all(
        (p["process"], p["exe"]) == ("openroad", "sha256sum")
        for p in doc["excluded_name_mismatches"]
    )
    assert doc["verified_trials"] == 12 and doc["identical_inputs"]["context"] == identity.EXPECTED
    assert len(doc["receipts"]) == 12
    for receipt in doc["receipts"]:
        record = data[receipt["environment"]][receipt["kind"], "trial", receipt["run"]]
        assert record["quality"] == receipt["quality"] and record["otq"] == receipt["otq"]
        assert abs(record["quality"] - receipt["reward"]) < 0.001
    assert doc["cpus"] == 16 and doc["memory_B"] == 24 * 2**30 and doc["pids"] == 4096
    assert doc["ipc"] == "private" and doc["network"] == "none" and not doc["privileged"]
    assert doc["storage_limit_B"] == 30 * 2**30
    assert len({v["without_dates"] for v in doc["layouts"].values()}) == 1
    assert len(set(doc["continued_odb"].values())) == 1
    assert doc["cap_drop"] == ["ALL"] and set(doc["cap_add"]) == {
        "CHOWN",
        "DAC_OVERRIDE",
        "FOWNER",
        "KILL",
        "SETGID",
        "SETUID",
    }
    for file in ("route.odb", "gates.v"):
        assert (
            len(
                {r["flow", "checksums", i]["files"][file] for r in data.values() for i in [1, 2, 3]}
            )
            == 1
        )
    for name, rows in data.items():
        for i in [1, 2, 3]:
            ref = name + str(i)
            assert rows["flow", "checksums", i]["files"]["route.gds"] == doc["layouts"][ref]["raw"]
            assert doc["continued_odb"][ref] == rows["recovery", "verified", i]["continued"]
            assert (
                rows["docker", "build", i]["cache_hits"] <= 1
                if i == 1
                else rows["docker", "build", i]["cache_hits"] >= 29
            )
            if name == "native":
                seen = {
                    p["exe"]
                    for p in doc["observed"]
                    if p["run"] == i
                    and p["kind"] == "oracle"
                    and p["same_kernel"]
                    and p["elf_machine"] == 62
                    and p["runtime"] == "container"
                }
                assert seen >= {"openroad", "klayout"}
    return doc


def display(x):
    return "—" if x is None else f"{x:.4f}" if x < 1 else f"{x:.2f}"


def report():
    data = {name: validate(read(PUBLIC / (name + ".jsonl")), name) for name in ["tcg", "native"]}
    evidence = crosscheck(data)
    print("Harbor cgroup samples checked", telemetry.check(PUBLIC / "telemetry.jsonl.gz", data))
    out = [
        "# 三轮计时明细",
        "",
        "时间单位为秒。第 1 轮使用禁用任务构建缓存的镜像，后两轮复用缓存。热启动列取两轮中位数。倍率为旧环境墙钟时间除以原生墙钟时间。",
        "",
        "| 项目 | 阶段 | TCG 首轮 | 原生首轮 | 首轮倍率 | TCG 热 | 原生热 | 热倍率 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for kind, stage, i in data["tcg"]:
        if i != 1 or stage in ["checksums", "b_archive", "verified", "plain_odb"]:
            continue
        values = []
        for indices in [[1], [2, 3]]:
            t, n = [
                statistics.median(env[kind, stage, j]["wall_s"] for j in indices)
                for env in data.values()
            ]
            values += [display(t), display(n), f"{t / n:.2f}×"]
        out.append("| " + " | ".join([kind, NAMES[stage]] + values) + " |")
    out += [
        "",
        "## 各轮资源数据",
        "",
        "每格按第 1、2、3 轮排列。交付 CPU 秒按官方时钟的起止计数计算，其他 Harbor 阶段按采样区间计算。峰值为 MiB，读写为字节。破折号表示无有效计数，不能当作 0。I/O 为 cgroup 块设备计数，另附 wait4 块计数。内存文件系统的访问不会等量落盘。",
        "",
    ]
    for label, env in data.items():
        out += [
            "### " + label,
            "",
            "| 项目 | 阶段 | 墙钟 s | CPU s | 峰值 MiB | 读 B | 写 B |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
        for kind, stage, i in env:
            if i != 1 or stage in ("checksums", "verified", "b_archive"):
                continue
            cells = []
            for k in ["wall_s", "cpu_s", "peak_memory_B", "rbytes", "wbytes"]:
                xs = [env[kind, stage, j].get(k) for j in [1, 2, 3]]

                if k == "cpu_s" and stage == "agent_execution":
                    xs = [env[kind, "trial", j]["agent_cpu_s"] for j in [1, 2, 3]]

                def fmt(v):
                    if v is None:
                        return "—"
                    if k in ("rbytes", "wbytes"):
                        return str(v)
                    return display(v / (2**20 if k == "peak_memory_B" else 1))

                cells.append(" / ".join(map(fmt, xs)))
            out.append("| " + " | ".join([kind, NAMES[stage]] + cells) + " |")
        out.append("")
    out += [
        "## 原生工具逻辑 I/O",
        "",
        "每格按三轮排列。以字节计，取 /proc/self/io 在等待子进程前后的 rchar 与 wchar 差值。包含监督进程自身的计数器读取。旧环境没有这组计数，因此不计算 I/O 倍率。",
        "",
        "| 项目 | 阶段 | 逻辑读 B | 逻辑写 B |",
        "|---|---|---:|---:|",
    ]
    for (k, s, i), row in data["native"].items():
        if i != 1 or "rchar" not in row:
            continue
        fields = [
            " / ".join(str(data["native"][k, s, j].get(x, "—")) for j in (1, 2, 3))
            for x in ("rchar", "wchar")
        ]
        out += ["| " + " | ".join([k, NAMES[s]] + fields) + " |"]
    out += [""]
    out += [
        "## I/O 交叉检查",
        "",
        "下表为各阶段落下的选定文件大小，单位为字节。仅用于核查有效产物。文件大小不能替代设备 I/O 计数。wait4 给出的读写块数保存在每轮 JSONL。",
        "",
    ]
    keys = [
        "rtl.vvp",
        "gates.v",
        "place.odb",
        "cts.odb",
        "route.odb",
        "route.def",
        "sta.log",
        "route.gds",
        "save.tar",
    ]
    out += ["| 测量 | " + " | ".join(keys) + " |", "|---|" + "---:|" * len(keys)]
    for ref, files in sorted(evidence["written_file_sizes"].items()):
        out += ["| " + ref + " | " + " | ".join(str(files[k]) for k in keys) + " |"]
    out += [
        "",
        "## 验收记录",
        "",
        "| 环境 | 轮次 | 交付 | 质量分 | OTQ | 合格 | 历史检查点 | task_passed |",
        "|---|---:|---|---:|---:|---|---:|---|",
    ]
    for name, env in data.items():
        for i in [1, 2, 3]:
            for kind in ["oracle", "noop"]:
                row = env[kind, "trial", i]
                out.append(
                    "| "
                    + " | ".join(
                        [name, str(i), kind]
                        + [
                            str(row[k])
                            for k in ["quality", "otq", "qualified", "checkpoints", "task_passed"]
                        ]
                    )
                    + " |"
                )
    out.append("")
    print("TCG / native records checked", *(len(env) for env in data.values()))
    for name in ["gates.v", "route.odb", "route.gds"]:
        print(
            name,
            len(
                {
                    env["flow", "checksums", n]["files"][name]
                    for env in data.values()
                    for n in [1, 2, 3]
                }
            ),
            "digests",
        )
    return "\n".join(out)


if __name__ == "__main__":
    assert __debug__
    dest = HERE / "TIMINGS.md"
    if len(sys.argv) == 3 and sys.argv[1] == "--publish":
        publish(Path(sys.argv[2]))
        dest.write_text(report())
    else:
        assert len(sys.argv) == 1 and dest.read_text() == report()
        print("PASS")
