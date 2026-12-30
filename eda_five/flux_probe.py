"""Only exercise the public preflight contract on a temporary local filesystem."""

import hashlib
import json
import tempfile
import sys
from pathlib import Path


def preflight(e):
    paths = {
        k: Path(e[k])
        for k in (
            "TASK_PROMPT_PATH",
            "TASK_WORK_DIR",
            "FLUXBENCH_INPUT_ROOT",
            "FLUXBENCH_OUTPUT_ROOT",
            "FLUXBENCH_TASK_FILE",
        )
    }
    if (
        not paths["TASK_PROMPT_PATH"].read_text().strip()
        or not paths["FLUXBENCH_INPUT_ROOT"].is_dir()
    ):
        raise ValueError("inputs")
    task = json.loads(paths["FLUXBENCH_TASK_FILE"].read_text())
    if "eda" not in task or task["eda"] is not None:
        raise ValueError("offline only")
    paths["TASK_WORK_DIR"].mkdir(exist_ok=True)
    out = paths["FLUXBENCH_OUTPUT_ROOT"]
    out.mkdir(exist_ok=True)
    (out / "smoke_probe.txt").write_text("ok\n")


def verify(guide_path, page_path):
    guide = Path(guide_path).read_text()
    for key in [
        "TASK_PROMPT_PATH",
        "TASK_WORK_DIR",
        "FLUXBENCH_INPUT_ROOT",
        "FLUXBENCH_OUTPUT_ROOT",
        "FLUXBENCH_TASK_FILE",
        "smoke_probe.txt",
        "linux/amd64",
        "dc_shell",
        "innovus",
        "pt_shell",
    ]:
        assert key in guide
    page = Path(page_path).read_text()
    assert "PicoRV32" in page and "NVDLA" in page and "worker" in page
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "prompt").write_text("Offline smoke")
        (p / "inputs").mkdir()
        e = {
            k: str(p / v)
            for k, v in zip(
                [
                    "TASK_PROMPT_PATH",
                    "TASK_WORK_DIR",
                    "FLUXBENCH_INPUT_ROOT",
                    "FLUXBENCH_OUTPUT_ROOT",
                    "FLUXBENCH_TASK_FILE",
                ],
                ["prompt", "work", "inputs", "outputs", "task.json"],
            )
        }
        for mode in [None, {}, None]:
            (p / "task.json").write_text(json.dumps({"eda": mode}))
            try:
                preflight(e)
            except ValueError:
                assert mode == {} and not (p / "outputs/smoke_probe.txt").exists()
            else:
                f = p / "outputs/smoke_probe.txt"
                assert mode is None and f.read_bytes() == b"ok\n"
                f.unlink()
    print(
        json.dumps(
            dict(
                level="local schema only",
                guide_sha256=hashlib.sha256(guide.encode()).hexdigest(),
                accepted=2,
                live_rejected=1,
                uploads=0,
                model_calls=0,
                platform_trials=0,
            )
        )
    )


if __name__ == "__main__":
    verify(*sys.argv[1:])
