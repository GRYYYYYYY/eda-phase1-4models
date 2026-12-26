"""Independent raw-evidence recount. No imports from the main scorer or its summaries."""

import csv, json, hashlib, gzip, zlib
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


def audit_artifact(trial):
    """Independently hash the listed uncompressed ODB, even for a failed design."""

    def issue(code):
        return "REVIEW", code, "NA"

    path = trial
    for component in ("verifier", "artifacts", "graded_final", "MANIFEST.json"):
        path = path / component
        if path.is_symlink():
            return issue("MANIFEST_UNSAFE")
    if not path.is_file():
        return issue("MANIFEST_MISSING")
    try:
        manifest = read(path)
        entries = manifest["files"]
        locations = manifest.get("source_dirs", {})
        if not isinstance(locations, dict) or not isinstance(
            locations.get("endorse") or "", str
        ):
            return issue("MANIFEST_INVALID")
        if not isinstance(entries, list):
            return issue("MANIFEST_INVALID")
        record = None
        for entry in entries:
            if not isinstance(entry["path"], str):
                return issue("MANIFEST_INVALID")
            if entry["path"] == "6_final.odb":
                if record is not None:
                    return issue("MANIFEST_INVALID")
                record = entry
    except (OSError, ValueError, TypeError, KeyError):
        return issue("MANIFEST_INVALID")
    if record is None:
        return issue("ODB_UNLISTED")
    stored = record.get("stored_as")
    if stored not in ("6_final.odb", "6_final.odb.gz"):
        return issue("ODB_UNSAFE")
    expected = record.get("sha256")
    if (
        not isinstance(expected, str)
        or len(expected) != 64
        or any(x not in "0123456789abcdef" for x in expected)
    ):
        return issue("MANIFEST_INVALID")
    odb = path.parent / stored
    if odb.is_symlink():
        return issue("ODB_UNSAFE")
    if not odb.is_file():
        return issue("ODB_MISSING")
    digest = hashlib.sha256()
    n = 0
    try:
        with (gzip.open if stored.endswith(".gz") else open)(odb, "rb") as f:
            while chunk := f.read(1 << 20):
                digest.update(chunk)
                n += len(chunk)
    except (EOFError, OSError, zlib.error):
        return issue("ODB_UNREADABLE")
    if digest.hexdigest() != expected:
        return issue("ODB_DIGEST_MISMATCH")
    if n == 0 or ("bytes" in record and record["bytes"] != n):
        return issue("ODB_SIZE_MISMATCH")
    checks = trial / "verifier/final_checks.json"
    if checks.is_file():
        try:
            if checks.is_symlink():
                return issue("FINAL_CHECKS_INVALID")
            attested = read(checks)
            if not isinstance(attested, dict):
                return issue("FINAL_CHECKS_INVALID")
            if attested.get("input_odb_sha256") not in (None, expected):
                return issue("FINAL_CHECKS_MISMATCH")
        except (OSError, ValueError):
            return issue("FINAL_CHECKS_INVALID")
    return "VERIFIED", "NA", expected


def capture(p, *, with_version=False):
    def captured(claim="unknown", event_id="NA", version=None):
        return (claim, event_id, version) if with_version else (claim, event_id)

    trace = p / "public.jsonl"
    if not trace.exists() or not trace.stat().st_size:
        return captured()
    lines = trace.read_text().splitlines()
    try:
        event = json.loads(lines[-1])
    except ValueError:
        return captured()
    if (
        event.get("type") != "final"
        or event.get("confirmed") is not True
        or event.get("truncated")
    ):
        return captured()
    assert event["parser"] in ("p1.1-2", "p1.2-1") and event["decision"] in {
        "complete",
        "failure",
        "insufficient",
        "none",
        "step",
    }
    return captured(event["decision"], f"{p.name}:{len(lines)}", event["parser"])


def audit_owner_bill(folder, start, limits, record, proof, vault):
    """Independently link the provider's complete list, every POST and every bill."""
    if (start["stage"], start["route"], start["channel"]) != ("probe", "CO55", "ssy"):
        return False
    decision = vault / "co55-owner-probe.json"
    if decision.is_symlink() or decision.stat().st_mode & 0o077:
        return False
    owner = read(decision)
    seal = hashlib.sha256(decision.read_bytes()).hexdigest()
    if (
        limits["owner_probe_sha256"] != seal
        or proof["owner_probe_sha256"] != seal
        or owner["kind"] != "project_owner_direct"
        or owner["approved"] is not True
        or owner["route"] != "CO55"
        or owner["stage"] != "probe"
        or owner["pilot_authorized"] is not False
        or owner["independent_review"] is not False
        or owner["budget"]
        != {k: limits[k] for k in ("meter", "unit", "probe", "total")}
        or limits["independent_review"] is not False
        or limits["exploratory"] is not True
        or proof["kind"] != "ssy_owner_probe_receipt"
        or proof["independent_review"] is not False
        or proof.get("reviewer")
        or not proof["origin_ref"].strip()
        or record["tool_return_verified"] is not True
        or record.get("infra_confirmed")
    ):
        return False
    session = proof["session"]
    if (
        session["route"] != "CO55"
        or session["attempt"] != folder.name
        or session["complete"] is not True
        or session["request_sha256"]
        != hashlib.sha256(record["request_id"].encode()).hexdigest()
    ):
        return False
    count = len(list(folder.glob("post-*.json")))
    if not 2 <= count <= 3 or len(list(folder.glob("response-*.json"))) != count:
        return False
    request_digests = [read(folder / f"response-{i}.json") for i in range(1, count + 1)]
    for label in ("message_sha256", "body_sha256", "response_sha256"):
        refs = [v[label] for v in request_digests if v.get(label)]
        if len(set(refs)) != len(refs) or (
            label != "message_sha256" and len(refs) != count
        ):
            return False
    requests = set()
    covered = set()
    returned = False
    for item in session["requests"]:
        idx = item["sequence"]
        key = item["request_sha256"]
        if (
            type(idx) is not int
            or not 1 <= idx <= count
            or key in requests
            or not isinstance(key, str)
            or len(key) != 64
            or set(key) - set("0123456789abcdef")
        ):
            return False
        post = read(folder / f"post-{idx}.json")
        result = request_digests[idx - 1]
        if (
            post["seq"] != idx
            or any(result.get(k) != v for k, v in post.items())
            or result["status"] != 200
            or result["sse"] is not True
            or result.get("stream_error")
            or result["stream_complete"] is not True
            or result["observed"] != record["observed"]
            or result["stop_reason"] != ("end_turn" if idx == count else "tool_use")
            or result["prior_tool_result"] is not (idx > 1)
            or item["mixed"] is not False
            or item["fallback"] is not False
            or item["provider"] != record["provider"]
            or item["provider_model"] != record["provider_model"]
        ):
            return False
        if "message_sha256" in item:
            if not item["message_sha256"] or item["message_sha256"] != result.get(
                "message_sha256"
            ):
                return False
        elif key not in result["request_refs"].values():
            return False
        returned |= idx > 1 and result.get("returns_success") is True
        covered.add(idx)
        requests.add(key)
    if (
        covered != set(range(1, count + 1))
        or not returned
        or len(requests) != record["calls"]
    ):
        return False
    pages = proof["bill_pages"]
    seen = set()
    total = 0
    for page in pages:
        data = page["data"]
        if (
            page["code"] != 0
            or data["list_type"] != "bill"
            or data["total"] != len(requests)
            or data["total_pages"] != len(pages)
            or data["page"] in seen
        ):
            return False
        seen.add(data["page"])
        for row in data["results"]:
            if (
                row["record_type"] != "bill"
                or row["is_byok"] is not False
                or row["model_name"]
                not in (start["requested"], start["canonical_model"])
                or row["request_sha256"] not in requests
                or type(row["display_total_amount"]) is not int
                or row["display_total_amount"] < 0
            ):
                return False
            requests.remove(row["request_sha256"])
            total += row["display_total_amount"]
    return (
        not requests
        and seen == set(range(1, len(pages) + 1))
        and Decimal(str(record["cost"])) * 10000000 == total
    )


def audit_proof(p, m, r, *, settlement=False):
    # Recompute from the private export independently of the launcher verdict.
    ch = "ssy" if m["route"].startswith("C") else "chatgpt"
    amount = r.get("cost" if ch == "ssy" else "subscription")
    b = read(p / "limits.json")
    if b.get("authority") == "project_owner_direct" and (
        m["stage"] != "probe" or m["route"] != "CO55" or m["channel"] != "ssy"
    ):
        return False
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
    if not isinstance(key, str) or len(key) != 64 or set(key) - set("0123456789abcdef"):
        return False
    file = vault / (key + ".json")
    if file.is_symlink() or hashlib.sha256(file.read_bytes()).hexdigest() != key:
        return False
    proof = read(file)
    if b.get("authority") == "project_owner_direct":
        try:
            if file.stat().st_mode & 0o077 or not audit_owner_bill(
                p, m, b, r, proof, vault
            ):
                return False
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            return False
    else:
        idx = read(vault / "reviewed.json")[key]
        if (
            idx["channel"] != ch
            or idx["kind"] != "receipt"
            or not idx["origin_ref"]
            or not idx["reviewer"]
        ):
            return False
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
        for field in ("calls", "cost", "subscription"):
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


def main(reports=None):
    assert __debug__
    if reports is None:
        reports = base / "reports"
        if (reports / "phase1_2").is_dir():
            reports /= "phase1_2"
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
    c = rows(reports / "calibration.csv")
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
    artifacts = {}
    requests = set()
    probes = set()
    ledger = defaultdict(list)
    units = defaultdict(set)
    checked = []
    attempt_rows = rows(reports / "attempts.csv")
    by_attempt = {a["attempt"]: a for a in attempt_rows}
    assert len(by_attempt) == len(attempt_rows)
    attempts = 0
    started = Counter()
    grouped = defaultdict(dict)
    metrics = Counter()
    for p in (base / "raw/attempts").glob("*/start.json"):
        x = read(p)
        attempts += 1
        summary = by_attempt[p.parent.name]
        assert all(summary[k] == x[k] for k in ("stage", "route", "run_id"))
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
        for key in ("calls", "cost", "subscription"):
            assert summary[key] == str(rec.get(key, "NA")), (key, "receipt mismatch")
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
        g = official(p.parent / "trial", None)
        if g:
            assert rid not in valid
            valid[rid] = g
            claims[rid] = capture(p.parent, with_version=True)
            artifacts[rid] = audit_artifact(p.parent / "trial")
            assert (
                tuple(
                    summary[field]
                    for field in ("artifact_status", "artifact_reason", "odb")
                )
                == artifacts[rid]
            )
    assert len(attempt_rows) == attempts
    assert all(row["route"] in probes for row in manifest[:8] if row["run_id"] in valid)
    runs = rows(reports / "runs.csv")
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
            assert (run["claim"], run["claim_event"]) == claims[key][:2], key
            if claims[key][2]:
                assert run["parser"] == claims[key][2], key
            assert (
                run["artifact_status"],
                run["artifact_reason"],
                run["odb"],
            ) == artifacts[key], key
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
        x["pair_id"]: x["outcome"] for x in rows(reports / "paired.csv")
    }
    s = read(reports / "summary.json")
    integrity = Counter(item[0] for item in artifacts.values())
    issues = Counter(
        reason for status, reason, _ in artifacts.values() if status == "REVIEW"
    )
    assert dict(integrity) == s["artifacts"] and dict(issues) == s["artifact_issues"]
    assert (
        metrics["valid"] == s["metrics"]["valid"]
        and metrics["success"] == s["metrics"]["success"]
    )
    counts = statement_counts(checked)
    for metric, value in counts.items():
        assert value == s["metrics"][metric], (metric, value, s["metrics"][metric])
    pilot = Counter(summaries[g["pair_id"]] for g in manifest[:8:2])
    progress = rows(reports / "phase1_1_status.csv")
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
                artifacts=integrity,
                artifact_issues=issues,
                verified_request_ids=len(requests),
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
    main(base / "reports/phase1_2")
