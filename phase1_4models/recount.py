"""Independent raw-evidence recount. No imports from the main scorer or its summaries."""

import csv, json, hashlib, gzip
from collections import Counter, defaultdict
from pathlib import Path

base = Path(__file__).resolve().parent


def read(p):
    return json.loads(p.read_bytes())


def rows(p):
    with p.open(newline="") as f:
        return list(csv.DictReader(f))


def grade(path):
    v = path / "verifier"
    r = read(v / "rubric_result.json")
    reward = float((v / "reward.txt").read_text())
    if r.get("final_quality_available") is not True:
        return None
    assert abs(reward - r["final_quality_score"]) <= 0.00005001
    assert type(r["final_qualified"]) is bool
    return (
        r["final_qualified"],
        r["final_quality_score"],
        r["otq_score"] if r["otq_available"] else "NA",
        r["task_passed"],
    )


def official(path, mode):
    p = read(path / "execution_policy.json")
    t = read(path / "result.json")
    assert p["reference_check"] == mode and p["mode"] == (
        "reference-validation" if mode else "solving-rollout"
    )
    assert p["solution_injection_authorized"] == (mode == "oracle") and p[
        "no_model_calls"
    ] == bool(mode)
    if (
        t["exception_info"]
        and t["exception_info"]["exception_type"] != "AgentTimeoutError"
    ):
        return None
    if not t.get("verifier_result"):
        return None
    assert read(path / "agent_clock_end.json")["state"] == "sealed-before-test-upload"
    iso = read(path / "isolation.json")
    assert (
        iso["network_mode"] == "none"
        and iso["allocated_cpus"] == 16
        and iso["memory_bytes"] == 25769803776
        and iso["actual_image_id"]
    )
    a = grade(path)
    if a:
        assert abs(t["verifier_result"]["rewards"]["reward"] - a[1]) <= 0.00005001
    return a


def main():
    manifest = rows(base.parent / "EDA_Phase1_4Models/phase1_96.csv")
    assert len(manifest) == len(set(x["run_id"] for x in manifest)) == 96
    known = {}
    controls = Counter()
    valid_controls = set()
    for p in (base / "raw/calibration").glob("*.json"):
        m = read(p)
        g = official(p.with_suffix(""), m["check"])
        known[p.stem] = g
        controls["official_graded" if g else "official_blocked"] += 1
    for p in (base / "raw/supplemental").glob("*/meta.json"):
        x = read(p)
        d = p.parent
        g = grade(d)
        known[d.name] = g
        assert (d / "guard/runner/sealed.json").exists() and (
            d / "guard/runner/uploaded.json"
        ).exists()
        if not g:
            controls["supplemental_unavailable"] += 1
            continue
        v = d / "verifier/artifacts/graded_final"
        oracle = x["check"] == "oracle"
        assert g[0] == oracle and abs(g[1] - int(oracle)) < 0.001
        if oracle:
            f = v / "6_final.odb"
            archived = f if f.exists() else f.with_suffix(".odb.gz")
            with (open if f.exists() else gzip.open)(archived, "rb") as stream:
                assert (
                    hashlib.file_digest(stream, "sha256").hexdigest()
                    == x["final_sha256"]
                )
        else:
            assert x["final_sha256"] is None
        valid_controls.add((x["design"], x["check"]))
        controls["supplemental_expected"] += 1
    if (base / "raw/supplemental").exists():
        assert len(valid_controls) == 8
    c = rows(base / "reports/calibration.csv")
    assert len(known) == len(c)
    for row in c:
        val = known[row["trial"]]
        assert bool(val) == (row["status"] == "EXPECTED")
        if val:
            assert (str(val[0]), val[1], str(val[3])) == (
                row["qualified"],
                float(row["quality"]),
                row["task_passed"],
            )
    ids = {
        "CO55": "anthropic/claude-opus-5.5",
        "CF52": "anthropic/claude-fable-5.2",
        "XS61": "gpt-6.1-sol",
        "XA63": "gpt-6.3-astra",
    }
    valid = {}
    attempts = 0
    grouped = defaultdict(dict)
    metrics = Counter()
    for p in (base / "raw/attempts").glob("*/start.json"):
        x = read(p)
        attempts += 1
        if x["stage"] != "pilot" or not all(
            (p.parent / t).exists()
            for t in ("receipt.json", "end.json", "trial/result.json")
        ):
            continue
        rec = read(p.parent / "receipt.json")
        rid = x["run_id"]
        row = next(y for y in manifest[:8] if y["run_id"] == rid)
        request = ids[row["route"]]
        model = row["canonical_model"]
        if not (
            rec["attempt"] == p.parent.name
            and rec.get("proof_ref")
            and rec.get("client_version")
            == ("2.1.355" if row["route"].startswith("C") else "0.179.0")
            and rec["requested"] == request
            and rec["observed"] in [request, model]
            and rec["provider_model"] == model
            and rec["provider"] not in ["", None, "unknown", "NA"]
            and rec["permission"] is True
            and rec["mixed"] is False
            and rec["fallback"] is False
            and rec["effort_requested"] == "high"
            and rec.get("effort_actual", "unknown") in ["high", "unknown"]
            and rec.get("effort_accepted") is not False
        ):
            continue
        g = official(p.parent / "trial", None)
        if g:
            assert rid not in valid
            valid[rid] = g
    runs = rows(base / "reports/runs.csv")
    assert len(runs) == 96
    for row, run in zip(manifest, runs, strict=True):
        key = row["run_id"]
        assert key == run["run_id"] and (run["status"] == "VALID") == (key in valid)
        grouped[row["pair_id"]][row["condition"]] = (
            valid[key][0] if key in valid else None
        )
        if key in valid:
            g = valid[key]
            assert (
                str(g[0]) == run["qualified"]
                and g[1] == float(run["quality"])
                and str(g[2]) == run["otq"]
                and str(g[3]) == run["task_passed"]
            )
            metrics["success"] += g[0]
            metrics["valid"] += 1
    summaries = {}
    for k, v in grouped.items():
        a, b = v["A"], v["B"]
        summaries[k] = (
            "missing"
            if None in [a, b]
            else "both"
            if a and b
            else "A_only"
            if a
            else "B_only"
            if b
            else "neither"
        )
    assert len(summaries) == 48 and summaries == {
        x["pair_id"]: x["outcome"] for x in rows(base / "reports/paired.csv")
    }
    s = read(base / "reports/summary.json")
    assert (
        metrics["valid"] == s["metrics"]["valid"]
        and metrics["success"] == s["metrics"]["success"]
    )
    print(
        json.dumps(
            dict(
                verified=True,
                controls=controls,
                slots=len(runs),
                pairs=Counter(summaries.values()),
                attempts=attempts,
                valid=len(valid),
                success=metrics["success"],
                delivery=metrics["success"] / len(valid) if valid else "NA",
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
