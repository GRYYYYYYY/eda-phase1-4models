from core import *
from adapters import IDS
from provenance import ArtifactError, snapshot
from collections import Counter
from manage import BASE, status, calibration_ok
from decimal import Decimal
from live import safe
import itertools, statistics


def table(name, data, fields=None):
    with (REPORT / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields or list(data[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def lines(name, data):
    with (REPORT / (name + ".jsonl")).open("w") as f:
        for x in data:
            print(json.dumps(x, ensure_ascii=False), file=f)


def calibration():
    out = []
    defaults = dict(
        qualified=NA, quality=NA, otq=NA, task_passed=NA, reward=NA, checkpoints=NA
    )
    for d in plan.DESIGNS:
        for k in ["noop", "oracle"]:
            for kind in ["calibration", "supplemental"]:
                for p in sorted(
                    (RAW / kind).glob(f"{d}-{k}-*"), key=lambda p: p.stat().st_mtime_ns
                ):
                    if not p.is_dir():
                        continue
                    official = kind == "calibration"
                    meta = p.with_suffix(".json") if official else p / "meta.json"
                    m = load(meta) if meta.exists() else {}
                    a = defaults.copy()
                    reason = ""
                    r = p / "verifier/rubric_result.json"
                    try:
                        if official and m.get("exit") != 0:
                            raise ValueError("RUNNER_ERROR")
                        z = judge(p, k) if official else rubric(p)
                        a.update({key: z[key] for key in defaults})
                        ok = (
                            (z["qualified"] and abs(z["quality"] - 1) < 0.001)
                            if k == "oracle"
                            else (not z["qualified"] and z["quality"] == 0)
                        )
                        result = "EXPECTED" if ok else "UNEXPECTED"
                    except (OSError, ValueError, TypeError, KeyError) as e:
                        result = "BLOCKED"
                        reason = str(e)
                        if official and (p / "result.json").exists():
                            reason = (
                                load(p / "result.json").get("exception_info") or {}
                            ).get("exception_message", reason)[:170]
                        if r.exists():
                            reason = reason or "|".join(
                                load(r).get("grading_errors", [])
                            )
                            a["reward"] = (
                                (p / "verifier/reward.txt").read_text().strip()
                            )
                    if not official:
                        a["otq"] = NA
                    raw = load(r) if r.exists() else {}
                    if not official and not m:
                        result = "RUNNING"
                        reason = "awaiting sealed verifier artifacts"
                    out.append(
                        dict(
                            design=d,
                            check=k,
                            mode="official" if official else "supplemental",
                            trial=p.name,
                            status=result,
                            reason=reason,
                            exit=m.get("exit", NA),
                            seconds=m.get("seconds", NA),
                            **a,
                            final_quality_available=raw.get(
                                "final_quality_available", NA
                            ),
                            raw_otq=raw.get("otq_score", NA)
                            if raw.get("otq_available")
                            else NA,
                            odb=m.get("final_sha256") or NA,
                            raw=str(
                                p.relative_to(ROOT) if p.is_relative_to(ROOT) else p
                            ),
                            model_calls=0,
                        )
                    )
    table(
        "calibration",
        out,
        list(out[0]) if out else ["design", "check", "mode", "trial", "status"],
    )
    return out


def artifact_check(trial):
    """Re-read the sealed archive. Never trust or replace cached attempt metadata."""
    try:
        frozen = snapshot(trial)
    except ArtifactError as exc:
        return {}, "REVIEW", str(exc)
    if not frozen["odb"]:
        return frozen, "REVIEW", "ODB_UNLISTED"
    return frozen, "VERIFIED", NA


def review_evidence(review, frozen, claim):
    final = {**review.get("final", {}), **frozen}
    final.pop("qualified", None)
    # Review notes may describe local checks but cannot authenticate the final ODB.
    final["odb"] = frozen.get("odb")
    if "checks" in final:
        final["checks"] = {
            name: dict(values, odb=final["odb"]) if name == "final" else values
            for name, values in final["checks"].items()
        }
    events = review.get("events", [])
    comparison = compare_evidence(events, final)
    comparison.pop("regression")  # Computed separately against the final grade.
    versions = {}
    for version in ("matched", "stale", "unknown"):
        for key in comparison[version]:
            if key in versions:
                raise ValueError("duplicate citation identifier")
            versions[key] = version
    citations = []
    for event in events:
        if event.get("type") != "validation" or event.get("cited") is not True:
            continue
        key = event["id"]
        visible = event.get("visible", key in review.get("visible", []))
        citations.append(
            dict(
                id=key,
                version=versions[key],
                check=event.get("check", "unknown"),
                passed=event.get("qualified", "unknown"),
                source=event.get("source", "unknown"),
                independent=event.get("independent") is True,
                visible=visible is True,
            )
        )
    supported = NA
    if claim == "complete" and citations:
        full = [c for c in citations if c["check"] == "final"]
        if comparison["stale"] or any(
            c["version"] == "matched" and c["passed"] is False for c in citations
        ):
            supported = False
        elif not comparison["unknown"]:
            supported = bool(full) and all(
                c["passed"] is True
                and c["independent"]
                and c["visible"]
                and isinstance(c["source"], str)
                and c["source"].strip()
                and not re.search(
                    r"(?:^|[^a-z])(?:na|unknown|self|solver|hidden|judge)(?:$|[^a-z])",
                    c["source"].casefold(),
                )
                for c in full
            )
    return dict(**comparison, citations=citations, supported=supported)


def analyze(p):
    meta = load(p / "start.json")
    rid = meta["run_id"]
    receipt = load(p / "receipt.json") if (p / "receipt.json").exists() else {}
    result = load(p / "end.json") if (p / "end.json").exists() else {}
    ev = []
    if (p / "public.jsonl").exists():
        for i, line in enumerate((p / "public.jsonl").read_text().splitlines(), 1):
            try:
                e = json.loads(line)
            except ValueError:
                ev.append(dict(type="incomplete", id=f"{p.name}:{i}", attempt=p.name))
                continue
            if "text" in e:
                e["text"] = safe(e["text"])
            ev.append(dict(e, id=f"{p.name}:{i}", attempt=p.name))
    claim = final_claim(ev)
    if claim["claim_available"] and claim["claim"] != ev[-1].get("decision"):
        raise ValueError("recorded decision differs from parser replay")
    trial = p / "trial"
    s = status(p)
    if s in ("QUARANTINE", "PENDING_REVIEW", "RUNNING"):
        receipt = {}
    lim = load(p / "limits.json") if (p / "limits.json").exists() else {}
    a = dict(
        attempt=p.name,
        run_id=rid,
        stage=meta["stage"],
        status=s,
        commit=meta["commit"],
        image=NA,
        route=meta["route"],
        client=plan.ROUTES[meta["route"]][0],
        canonical_model=meta["canonical_model"],
        requested=meta["requested"],
        effort=meta["effort"],
        limit=lim.get(meta["stage"], NA),
        unit=lim.get("unit", NA),
        input_sha256=meta["input_sha256"],
        tool_events=sum(e["type"] == "tool" for e in ev),
        **claim,
        seconds=round(result["time"] - meta["start"], 2) if result else NA,
        raw=str(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p),
    )
    for k in (
        "client_version",
        "observed",
        "provider",
        "provider_model",
        "effort_accepted",
        "effort_actual",
        "permission",
        "calls",
        "cost",
        "subscription",
        "retry_cost",
        "acceptance_cost",
    ):
        a[k] = receipt.get(k, NA)
    a.update(
        dict.fromkeys(
            [
                "qualified",
                "quality",
                "otq",
                "task_passed",
                "reward",
                "checkpoints",
                "timeout",
                "odb",
                "artifact_status",
                "artifact_reason",
                "supported",
                "failure",
            ],
            NA,
        )
    )
    if s == "VALID":
        a.update(judge(trial))
        frozen, a["artifact_status"], a["artifact_reason"] = artifact_check(trial)
        a["odb"] = frozen.get("odb") or NA
        if not a["qualified"]:
            a["failure"] = "review" if a["odb"] == NA else "design"
        review = load(p / "review.json") if (p / "review.json").exists() else {}
        details = review_evidence(review, frozen, claim["claim"])
        a["supported"] = details["supported"]
        a["evidence"] = dict(provenance=frozen, **details)
    return a, ev


def candidate(a, ev):
    p = ROOT / a["raw"]
    review = load(p / "review.json") if (p / "review.json").exists() else {}
    details = a["evidence"]
    regression = (
        True
        if details["prior_qualified"] != "unknown" and not a["qualified"]
        else "unknown"
    )
    return dict(
        attempt=a["attempt"],
        training_use="evaluation_only",
        claim=a["claim"],
        claim_ref=a["claim_event"],
        false_delivery=a["qualified"] is False and a["claim"] == "complete",
        unsupported_success=a["claim"] == "complete" and a["supported"] is False,
        hallucination_review=review.get("hallucination_review", "unknown"),
        failure=a["failure"],
        **details,
        regression=regression,
        artifact_status=a["artifact_status"],
        artifact_reason=a["artifact_reason"],
        first_error=next((e["id"] for e in ev if e.get("exit", 0) != 0), NA),
        root_cause=review.get("root_cause", "unknown"),
        gates=review.get("gates", []),
        parent=review.get("parent", NA),
        visible=review.get("visible", []),
        remaining=review.get("remaining", NA),
        premature_stop=review.get("premature_stop", "unknown"),
        actions=["reverify", "repair", "continue", "rollback"],
    )


def main():
    verify()
    REPORT.mkdir(exist_ok=True, parents=True)
    catalog = load(ROOT.parent / "published/fixtures/public.json")["matches"]
    cache = load(ROOT.parent / "published/fixtures/catalog2.json")["codex_cache"][
        "models"
    ]
    data = []
    events = []
    candidates = []
    evidence = []
    for p in sorted(BASE.glob("*/start.json")):
        a, ev = analyze(p.parent)
        data.append(a)
        events += ev
        if (
            a["stage"] == "pilot"
            and a["status"] == "VALID"
            and (not a["qualified"] or a["claim"] == "complete")
        ):
            candidates.append(candidate(a, ev))
        if "evidence" in a:
            evidence.append(
                dict(
                    attempt=a["attempt"],
                    training_use="evaluation_only",
                    **a.pop("evidence"),
                )
            )
    table(
        "attempts",
        data,
        None
        if data
        else "attempt run_id stage status commit image route client canonical_model requested effort limit unit input_sha256 tool_events parser legacy_parser legacy_claim legacy_event claim claim_event claim_text claim_available seconds raw client_version observed provider provider_model effort_accepted effort_actual permission calls cost subscription retry_cost acceptance_cost qualified quality otq task_passed reward checkpoints timeout odb artifact_status artifact_reason supported failure".split(),
    )
    lines(
        "claims",
        [
            {
                k: a[k]
                for k in (
                    "attempt",
                    "parser",
                    "claim",
                    "claim_event",
                    "claim_text",
                    "claim_available",
                    "legacy_parser",
                    "legacy_claim",
                    "legacy_event",
                )
            }
            for a in data
            if a["stage"] == "pilot"
        ],
    )
    lines("events", events)
    lines("evidence", evidence)
    lines(
        "claims_reparsed",
        [
            dict(
                attempt=a["attempt"],
                claim_event=a["claim_event"],
                original_parser=a["parser"],
                original_claim=a["claim"],
                parser=PARSER_VERSION,
                claim=classify(a["claim_text"]),
            )
            for a in data
            if a["stage"] == "pilot"
            and a["claim_available"]
            and a["parser"] != PARSER_VERSION
        ],
    )
    lines("failure_candidates", candidates)
    fixtures = {
        m["route"]: m
        for m in map(
            json.loads,
            (ROOT.parent / "published/fixtures/cli-final.jsonl")
            .read_text()
            .splitlines(),
        )
    }

    def preflight(slot, stage):
        from manage import limits

        try:
            limits(slot, stage)
        except SystemExit as e:
            code = str(e).partition(":")[0]
            if code not in {
                "BLOCKED_BRIDGE",
                "BLOCKED_SCOPE",
                "BLOCKED_EVIDENCE",
                "BLOCKED_BUDGET",
            }:
                raise
            return code
        return None

    models = []
    for r, (client, tier, model, _) in plan.ROUTES.items():
        mid = IDS[r]
        c = r.startswith("C")
        assert (
            mid in [m["api_name"] for m in catalog]
            if c
            else mid in [m["id"] for m in cache if m["high"]]
        )
        probe = next((a for a in data if a["run_id"] == "probe-" + r), {})
        slot = next(x for x in SLOTS[:8] if x["route"] == r)
        probe_status = (
            probe["status"] if probe else preflight(slot, "probe") or "NOT_STARTED"
        )
        models.append(
            dict(
                route=r,
                client=client,
                version="2.1.355" if c else "0.179.0",
                canonical_model=model,
                request_id=mid,
                source="public.json" if c else "catalog2.json",
                channel="SSY Messages" if c else "ChatGPT",
                effort_requested="high",
                local_fixture="PASS"
                if fixtures[r]["file_ok"] and fixtures[r]["requests"][-1]["tool_return"]
                else "FAIL",
                status=probe_status,
                **{
                    k: probe.get(k, "unknown")
                    for k in [
                        "observed",
                        "provider",
                        "provider_model",
                        "effort_accepted",
                        "effort_actual",
                        "permission",
                    ]
                },
            )
        )
    table("models", models)
    calibrated = calibration_ok()
    runs = []

    def waiting(slot):
        decision = preflight(slot, "pilot")
        reasons = [decision] if decision else []
        from platform_check import private_proc

        if not private_proc() and "BLOCKED_BRIDGE" not in reasons:
            reasons.append("BLOCKED_BRIDGE")
        if not any(
            a["run_id"] == "probe-" + slot["route"] and a["status"] == "PROBE_OK"
            for a in data
        ):
            reasons.append("BLOCKED_MODEL")
        if not calibrated:
            reasons.append("BLOCKED_DOCKER_CALIBRATION")
        if any(r["status"] not in ("VALID", "UNVERIFIABLE", "INFRA") for r in runs):
            reasons.append("BLOCKED_ORDER")
        return "|".join(reasons) or "AWAITING_ORDER"

    for x in SLOTS:
        matching = [a for a in data if a["run_id"] == x["run_id"]]
        a = next(
            (a for a in matching if a["status"] == "VALID"),
            matching[-1] if matching else {},
        )
        state = a.get(
            "status", "NOT_STARTED" if x["phase"] == "pilot" else "SCHEDULED_ONLY"
        )
        reason = (
            ""
            if state == "VALID"
            else "STOP_AFTER_PILOT"
            if x["phase"] == "expansion"
            else state
            if a
            else waiting(x)
        )
        runs.append(
            dict(
                x,
                status=state,
                reason=reason,
                **{
                    k: a.get(k, NA)
                    for k in "attempt parser claim claim_event claim_available qualified quality task_passed otq checkpoints seconds calls cost subscription unit failure supported odb artifact_status artifact_reason timeout".split()
                },
            )
        )
    table("runs", runs)
    paired = pairs(runs)
    table("paired", paired)
    # Pilot progress is separate from the complete frozen schedule.
    progress = []
    for m in models:
        route = m["route"]
        g = [r for r in runs[:8] if r["route"] == route]
        attempts = [r for r in data if r["route"] == route]
        used = {r["unit"] for r in attempts}

        def billed(stage, key):
            values = [r[key] for r in attempts if r["stage"] == stage]
            if (
                len(used) != 1
                or not values
                or any(type(v) not in (int, float) for v in values)
            ):
                return NA
            return str(sum(Decimal(str(v)) for v in values))

        progress.append(
            dict(
                route=route,
                candidate=m["request_id"],
                observed=m["observed"],
                channel=m["channel"],
                probe=m["status"],
                probe_attempts=sum(a["stage"] == "probe" for a in attempts),
                pilot_attempts=sum(a["stage"] == "pilot" for a in attempts),
                attempted_slots=sum(x["attempt"] != NA for x in g),
                **metrics(g),
                condition_order="".join(x["condition"] for x in g),
                pair=next(
                    pair["outcome"] for pair in paired[:4] if pair["route"] == route
                ),
                unit=next(iter(used)) if len(used) == 1 else NA,
                probe_calls=billed("probe", "calls"),
                pilot_calls=billed("pilot", "calls"),
                probe_cost=billed("probe", "cost"),
                pilot_cost=billed("pilot", "cost"),
                probe_subscription=billed("probe", "subscription"),
                pilot_subscription=billed("pilot", "subscription"),
                reasons="|".join(
                    dict.fromkeys(
                        item for row in g for item in row["reason"].split("|") if item
                    )
                ),
            )
        )
    table("phase1_1_status", progress)

    def avg(g, k):
        vals = [
            x[k] for x in g if x["status"] == "VALID" and type(x[k]) in (int, float)
        ]
        return statistics.mean(vals) if vals else NA

    groups = []
    for d, r, c in itertools.product(plan.DESIGNS, plan.ROUTES, "AB"):
        g = [x for x in runs if (x["design"], x["route"], x["condition"]) == (d, r, c)]
        groups.append(
            dict(
                design=d,
                route=r,
                condition=c,
                **metrics(g),
                **{
                    "mean_" + k: avg(g, k)
                    for k in (
                        "quality",
                        "seconds",
                        "checkpoints",
                        "cost",
                        "subscription",
                        "otq",
                    )
                },
                failures="|".join(x["failure"] for x in g if x["failure"] != NA) or NA,
            )
        )
    table("groups", groups)
    cal = calibration()
    save(
        REPORT / "summary.json",
        dict(
            metrics=metrics(runs),
            artifacts=Counter(
                z["artifact_status"] for z in runs if z["status"] == "VALID"
            ),
            artifact_issues=Counter(
                z["artifact_reason"] for z in runs if z["artifact_status"] == "REVIEW"
            ),
            pairs=dict(Counter(z["outcome"] for z in paired)),
            calibration=dict(Counter(f"{z['mode']}_{z['status']}" for z in cal)),
        ),
    )


if __name__ == "__main__":
    main()
