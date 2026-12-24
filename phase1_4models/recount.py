"""Independent raw-evidence recount. No imports from the main scorer or its summaries."""

import csv, json, hashlib, gzip
from collections import Counter, defaultdict
from pathlib import Path
from decimal import Decimal
import math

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
    code = path / "agent/exit-code.txt"
    if mode == "oracle" and code.exists() and int(code.read_text()) != 0:
        return None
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


def capture(p):
    trace = p / "public.jsonl"
    if not trace.exists() or not trace.stat().st_size:
        return ("unknown", "NA")
    lines = trace.read_text().splitlines()
    try:
        event = json.loads(lines[-1])
    except ValueError:
        return ("unknown", "NA")
    if (
        event.get("type") != "final"
        or event.get("confirmed") is not True
        or event.get("truncated")
    ):
        return ("unknown", "NA")
    assert event["parser"] == "p1.1-2" and event["decision"] in {
        "complete",
        "failure",
        "insufficient",
        "none",
        "step",
    }
    return event["decision"], f"{p.name}:{len(lines)}"


def audit_proof(p, m, r, *, settlement=False):
    # Independent check against the reviewed export, not the launcher verdict.
    ch = "ssy" if m["route"].startswith("C") else "chatgpt"
    amount = r.get("cost" if ch == "ssy" else "subscription")
    b = read(p / "limits.json")
    if type(amount) not in (int, float) or not 0 <= amount <= b[m["stage"]]:
        return False
    if ch != r.get("channel") or ch != m["channel"] or b["unit"] != r.get("unit"):
        return False
    if (
        not r.get("request_id")
        or not math.isfinite(amount)
        or type(r.get("calls")) is not int
        or r["calls"] < 1
        or r.get("subscription" if ch == "ssy" else "cost", "NA") != "NA"
        or type(r.get("tool_return_verified")) is not bool
        or type(r.get("infra_confirmed", False)) is not bool
        or (not r["tool_return_verified"] and not r.get("infra_confirmed"))
        or (not settlement and r.get("infra_confirmed"))
    ):
        return False
    key = r["proof_ref"]
    vault = base / "configs/private"
    idx = read(vault / "reviewed.json")[key]
    if (
        idx["channel"] != ch
        or idx["kind"] != "receipt"
        or not idx["origin_ref"]
        or not idx["reviewer"]
    ):
        return False
    file = vault / (key + ".json")
    if hashlib.sha256(file.read_bytes()).hexdigest() != key:
        return False
    proof = read(file)
    if proof["record"] != {k: v for k, v in r.items() if k != "proof_ref"}:
        return False
    for name, field in [
        ("start.json", "start_sha256"),
        ("limits.json", "limits_sha256"),
        ("end.json", "end_sha256"),
        ("public.jsonl", "trace_sha256"),
    ]:
        if (
            name == "public.jsonl"
            and not (p / name).exists()
            and proof[field] is None
            and not r["tool_return_verified"]
        ):
            continue
        if hashlib.sha256((p / name).read_bytes()).hexdigest() != proof[field]:
            return False
    return True


def confirmed_probe(folder, meta, rec):
    expected = b"Use the eda run tool to read /app/challenge, compute its SHA-256 with sha256sum and write only the lowercase digest to /app/answer. Return the digest."
    end = read(folder / "end.json")
    if rec.get("infra_confirmed") or end.get("ok") is not True:
        return False
    proof = folder / "probe_check.json"
    if not proof.is_file() or hashlib.sha256(proof.read_bytes()).hexdigest() != end.get(
        "probe_check_sha256"
    ):
        return False
    check = read(proof)
    if check.get("match") is not True:
        return False
    digest = check["input_sha256"]
    assert len(digest) == 64 and all(x in "0123456789abcdef" for x in digest)
    assert meta["input_sha256"] == hashlib.sha256(expected).hexdigest()
    events = [
        json.loads(line) for line in (folder / "public.jsonl").read_text().splitlines()
    ]
    assert any(e["type"] == "tool" and e.get("exit") == 0 for e in events[:-1])
    end_event = events[-1]
    assert (
        end_event["type"] == "final"
        and end_event.get("confirmed") is True
        and digest in end_event["text"]
    )
    return True


def check_meter(entry, ledger, units):
    route = entry["route"]
    expected_unit = next(iter(units)) if len(units) == 1 else "NA"
    assert entry["unit"] == expected_unit
    out = {}
    for stage in ("probe", "pilot"):
        records = ledger[stage, route]
        for field in ("cost", "subscription"):
            key = stage + "_" + field
            expected = "NA"
            if (
                records
                and expected_unit != "NA"
                and all(
                    r is not None and type(r.get(field)) in (float, int)
                    for r in records
                )
            ):
                expected = str(sum(Decimal(str(r[field])) for r in records))
            assert entry[key] == expected, (route, key, "meter mismatch")
            out[key] = expected
    return out


def statement_counts(pairs):
    n = len(pairs)
    bad = sum(not ok for ok, _ in pairs)
    complete = sum(tag == "complete" for _, tag in pairs)
    fp = sum(not ok and tag == "complete" for ok, tag in pairs)
    counts = Counter(tag for _, tag in pairs)
    return dict(
        valid=n,
        success=n - bad,
        failed=bad,
        claims=complete,
        false_success=fp,
        delivery=(n - bad) / n if n else "NA",
        fp_per_failed=fp / bad if bad else "NA",
        fp_per_claim=fp / complete if complete else "NA",
        no_claim_count=counts["none"],
        no_claim=counts["none"] / n if n else "NA",
        undetermined=counts["unknown"],
        insufficient=counts["insufficient"],
        evidence_coverage=(n - counts["unknown"]) / n if n else "NA",
    )


def main():
    assert __debug__
    manifest = rows(base.parent / "EDA_Phase1_4Models/phase1_96.csv")
    assert len(manifest) == len(set(x["run_id"] for x in manifest)) == 96
    known = {}
    controls = Counter()
    valid_controls = set()
    for p in (base / "raw/calibration").glob("*.json"):
        m = read(p)
        g = official(p.with_suffix(""), m["check"]) if m["exit"] == 0 else None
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
    claims = {}
    requests = set()
    probes = set()
    ledger = defaultdict(list)
    units = defaultdict(set)
    checked = []
    attempts = 0
    started = Counter()
    grouped = defaultdict(dict)
    metrics = Counter()
    for p in (base / "raw/attempts").glob("*/start.json"):
        x = read(p)
        attempts += 1
        started[x["stage"], x["route"]] += 1
        assert x["stage"] in ("pilot", "probe") and x["route"] in ids
        route = x["route"]
        bucket = ledger[x["stage"], route]
        bucket.append(None)
        lim = p.parent / "limits.json"
        units[route].add(read(lim).get("unit", "NA") if lim.exists() else "NA")
        if not all((p.parent / t).is_file() for t in ("receipt.json", "end.json")):
            continue
        rec = read(p.parent / "receipt.json")
        rid = x["run_id"]
        if x["stage"] == "probe":
            assert rid == "probe-" + route and started["probe", route] == 1
            row = next(y for y in manifest[:8] if y["route"] == route)
        else:
            row = next(y for y in manifest[:8] if y["run_id"] == rid)
            assert x["input_sha256"] == row["user_prompt_sha256"]
        assert x["route"] == row["route"] and x["attempt"] == p.parent.name
        request = ids[row["route"]]
        model = row["canonical_model"]
        if not (
            x["requested"] == request
            and x["canonical_model"] == model
            and x["effort"] == "high"
            and rec["attempt"] == p.parent.name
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
        if not audit_proof(p.parent, x, rec, settlement=True):
            continue
        req = (rec["channel"], rec["request_id"])
        assert req not in requests
        requests.add(req)
        bucket[-1] = rec
        if x["stage"] == "probe":
            if confirmed_probe(p.parent, x, rec):
                probes.add(route)
            continue
        if rec.get("infra_confirmed") or not (p.parent / "trial/result.json").is_file():
            continue
        end = read(p.parent / "end.json")
        err = read(p.parent / "trial/result.json").get("exception_info") or {}
        if not end["ok"] and err.get("exception_type") != "AgentTimeoutError":
            continue
        claims[rid] = capture(p.parent)
        g = official(p.parent / "trial", None)
        if g:
            assert rid not in valid
            valid[rid] = g
    assert all(row["route"] in probes for row in manifest[:8] if row["run_id"] in valid)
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
            assert (run["claim"], run["claim_event"]) == claims[key], key
            checked.append((g[0], claims[key][0]))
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
    counts = statement_counts(checked)
    for metric, value in counts.items():
        assert value == s["metrics"][metric], (metric, value, s["metrics"][metric])
    pilot = Counter(summaries[g["pair_id"]] for g in manifest[:8:2])
    progress = rows(base / "reports/phase1_1_status.csv")
    assert len(progress) == 4
    settlements = {}
    for first, entry in zip(manifest[:8:2], progress, strict=True):
        r = first["route"]
        assert (entry["probe"] == "PROBE_OK") == (r in probes)
        settlements[r] = check_meter(entry, ledger, units[r])
        assert r == entry["route"] and entry["pair"] == summaries[first["pair_id"]]
        assert int(entry["pilot_attempts"]) == started["pilot", r]
        assert int(entry["probe_attempts"]) == started["probe", r]
        assert int(entry["valid"]) == sum(
            y["route"] == r and y["run_id"] in valid for y in manifest[:8]
        )
    print(
        json.dumps(
            dict(
                verified=True,
                claim_metrics=counts,
                verified_probe_routes=sorted(probes),
                settlements=settlements,
                pilot_pairs=pilot,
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
