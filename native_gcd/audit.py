"""Recheck private evidence and emit only aggregate identities, never trial material."""

import hashlib
import json
import sys
from pathlib import Path

import identity
import layout
import telemetry

ROOT = Path(__file__).resolve().parent
CAPS = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID"]


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def trial(folder, kind):
    iso = read(folder / "isolation.json")
    policy = read(folder / "execution_policy.json")
    security = read(folder / "ic_atlas_security.json")["services"]["main"]
    assert policy == dict(
        mode="reference-validation",
        reference_check=kind,
        solution_injection_authorized=kind == "oracle",
        no_model_calls=True,
    )
    assert iso["network_mode"] == security["network_mode"] == "none"
    assert not security["privileged"] and security["ipc"] == "private"
    assert security["build"]["network"] == "none"
    assert iso["cap_drop"] == ["ALL"] and sorted(iso["cap_add"]) == sorted(CAPS)
    assert (iso["allocated_cpus"], iso["memory_bytes"], iso["pids_limit"]) == (16, 24 * 2**30, 4096)
    assert iso["context_sha256"] == identity.EXPECTED
    grade = read(folder / "verifier/rubric_result.json")
    oracle = kind == "oracle"
    assert (folder / "verifier/reward.txt").is_file()
    assert abs(float((folder / "verifier/reward.txt").read_text()) - int(oracle)) < 0.001
    assert not grade["task_passed"] and grade["task_passed_threshold"] == 1.01
    assert grade["final_qualified"] == oracle and grade["verified_history_count"] == int(oracle)
    assert read(folder / "result.json")["exception_info"] is None
    if oracle:
        assert (
            sha(folder / "agent/checkpoint_inputs/iter_000/out/6_final.odb")
            == read(folder / "verifier/final_checks.json")["input_odb_sha256"]
        )
    return dict(
        context=iso["context_sha256"],
        **{
            name: sha(folder / name)
            for name in (
                "official_tests_manifest.json",
                "source_tests_manifest.json",
                "task_config.toml",
                "runtime_config.json",
            )
        },
    )


def result(folder, samples=None):
    all_trials = []
    receipts = []
    layouts = {}
    artifacts = {}
    outputs = {}
    for name in ["tcg", "native"]:
        paths = (
            [folder / "native2/series"]
            if name == "native"
            else sorted((folder / "baseline").glob("trial*/raw/run"))
        )
        for kind in ["oracle", "noop"]:
            candidates = [
                c
                for p in paths
                for c in p.glob("gcd-" + kind + "-*")
                if c.is_dir() and (c / "verifier/rubric_result.json").exists()
            ]
            valid = []
            for c in sorted(candidates, key=lambda t: read(t / "result.json")["started_at"]):
                # Reject failed EXDEV delivery in the standalone, pre-calibration attempt.
                if (
                    kind == "oracle"
                    and (c / "agent/oracle.txt").exists()
                    and "Invalid cross-device link"
                    in (c / "agent/oracle.txt").read_text(errors="replace")
                ):
                    assert not (c / "agent/checkpoint_inputs").exists()
                    continue
                valid.append(trial(c, kind))
                if samples is not None:
                    samples.extend(telemetry.collect(c, name, kind, len(valid)))

                def size(d):
                    return sum(
                        f.stat().st_size for f in d.rglob("*") if f.is_file() and not f.is_symlink()
                    )

                grade = read(c / "verifier/rubric_result.json")
                receipts.append(
                    dict(
                        environment=name,
                        kind=kind,
                        run=len(valid),
                        agent_log_tree_B=size(c / "agent"),
                        verifier_log_tree_B=size(c / "verifier"),
                        profile=sha(c / "result.json"),
                        rubric=sha(c / "verifier/rubric_result.json"),
                        quality=grade["final_quality_score"],
                        otq=grade["otq_score"],
                        reward=float((c / "verifier/reward.txt").read_text()),
                    )
                )

            assert len(valid) == 3, (name, kind, len(valid))
            all_trials += valid
        for kind in ["micro", "recovery"]:
            runs = paths if name == "native" else sorted((folder / kind).glob("trial*/raw/run"))
            for run in runs:
                identity.check(run / "work/gcd")
                for case in run.glob("flow[123]"):
                    layouts[name + case.name[-1]] = layout.inspect(case / "route.gds")
                    # Bytes produced by tools, independent of page cache and cgroup support.
                    artifacts[name + case.name[-1]] = {
                        f.name: f.stat().st_size
                        for f in case.iterdir()
                        if f.is_file()
                        and f.name
                        in [
                            "rtl.vvp",
                            "gates.v",
                            "place.odb",
                            "cts.odb",
                            "route.odb",
                            "route.def",
                            "route.gds",
                            "save.tar",
                            "sta.log",
                        ]
                    }
                for case in run.glob("recovery[123]"):
                    outputs[name + case.name[-1]] = sha(case / "continued.odb")
            if name == "native":
                break
    assert len(all_trials) == 12 and all(a == all_trials[0] for a in all_trials)
    assert len(layouts) == len(outputs) == 6
    assert len({l["without_dates"] for l in layouts.values()}) == 1
    assert len(set(outputs.values())) == 1
    proc = [
        json.loads(l) for l in (folder / "native2/series/processes.jsonl").read_text().splitlines()
    ]
    same_name = []
    transitions = []
    for p in proc:
        assert set(p) == {
            "run",
            "kind",
            "process",
            "exe",
            "elf_machine",
            "same_kernel",
            "arch",
            "runtime",
        }
        assert p["process"] in [
            "openroad",
            "klayout",
            "iverilog",
            "vvp",
            "verilator",
            "yosys",
            "sta",
        ]
        assert (
            p["same_kernel"]
            and p["arch"] == "x86_64"
            and p["elf_machine"] == 62
            and p["runtime"] == "container"
        )
        if p["process"] != p["exe"]:
            # comm and exe are separate procfs reads. Preserve the observation
            # separately. A hash helper is never evidence for the EDA process.
            assert (p["process"], p["exe"]) == ("openroad", "sha256sum")
            transitions.append(p)
        else:
            same_name.append(p)
    for i in [1, 2, 3]:
        assert {"openroad", "klayout"} <= {
            p["process"] for p in same_name if p["run"] == i and p["kind"] == "oracle"
        }
    return dict(
        verified_trials=len(all_trials),
        receipts=receipts,
        identical_inputs=all_trials[0],
        storage_limit_B=30 * 2**30,
        cpus=16,
        memory_B=24 * 2**30,
        pids=4096,
        ipc="private",
        network="none",
        privileged=False,
        cap_drop=["ALL"],
        cap_add=CAPS,
        layouts=layouts,
        written_file_sizes=artifacts,
        continued_odb=outputs,
        observed=same_name,
        excluded_name_mismatches=transitions,
    )


if __name__ == "__main__":
    assert __debug__
    output = ROOT / "measurements"
    output.mkdir(exist_ok=True)
    doc = result(Path(sys.argv[1]))
    (output / "audit.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
