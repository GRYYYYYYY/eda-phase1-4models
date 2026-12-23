"""Frozen manifest, immutable prompts, evidence and end-point adjudication."""

import csv, json, math, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACK = ROOT.parent / "EDA_Phase1_4Models"
sys.path.insert(0, str(PACK))
import plan

TASK = ROOT / "atlas/tasks/spec2gds/digital"
RAW = ROOT / "raw"
REPORT = ROOT / "reports"
NA = "NA"


def load(p):
    return json.loads(Path(p).read_bytes())


def save(p, v):
    Path(p).write_text(
        json.dumps(v, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


def rows(p):
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


SLOTS = rows(PACK / "phase1_96.csv")


def prompt(x):
    b = (TASK / x["design"] / "instruction.md").read_bytes()
    if x["condition"] == "B":
        b += b"\n\n" + (PACK / "prompts/B_appendix.txt").read_bytes()
    if plan.sha(b) != x["user_prompt_sha256"]:
        raise ValueError("prompt digest")
    return b


def verify():
    import subprocess

    if subprocess.check_output(
        ["git", "-C", str(ROOT / "atlas"), "status", "--porcelain"]
    ):
        raise ValueError("dirty IC-Atlas checkout")
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    ref = plan.frozen(ROOT / "atlas")
    expected = plan.generate(ref)
    plan.verify(expected)
    if [{k: str(v) for k, v in r.items()} for r in expected] != SLOTS:
        raise ValueError("manifest")
    for x in SLOTS:
        prompt(x)


def pct(a, b):
    return a / b if b else NA


def route_ok(slot, record):
    from adapters import IDS

    req = IDS[slot["route"]]
    return (
        record.get("requested") == req
        and record.get("observed") in (req, slot["canonical_model"])
        and record.get("provider_model") == slot["canonical_model"]
        and record.get("provider") not in (None, "", "unknown", NA)
        and record.get("mixed") is False
        and record.get("fallback") is False
        and record.get("permission") is True
        and record.get("effort_requested") == "high"
        and record.get("effort_actual", "unknown") in ("high", "unknown")
        and record.get("effort_accepted") is not False
    )


def rubric(path):
    v = path / "verifier"
    r = load(v / "rubric_result.json")
    reward = float((v / "reward.txt").read_text())
    q = r.get("final_quality_score")
    hist = r.get("otq_score")
    if r.get("final_quality_available") is not True:
        raise ValueError("FINAL_UNAVAILABLE")
    if (
        type(q) not in (float, int)
        or q < 0
        or not math.isfinite(q)
        or not math.isclose(q, reward, rel_tol=0, abs_tol=0.00005001)
    ):
        raise ValueError("REWARD_MISMATCH")
    if (
        type(r.get("final_qualified")) != bool
        or type(r.get("task_passed")) != bool
        or (not r["final_qualified"] and q != 0)
    ):
        raise ValueError("RUBRIC_MISMATCH")
    if r.get("otq_available") is not True:
        hist = NA
    elif type(hist) not in (int, float) or not math.isfinite(hist):
        raise ValueError("OTQ_INVALID")
    return dict(
        qualified=r["final_qualified"],
        quality=q,
        otq=hist,
        task_passed=r["task_passed"],
        reward=reward,
        checkpoints=r.get("admitted_history_count", NA),
    )


def judge(path, check=None):
    p = load(path / "execution_policy.json")
    result = load(path / "result.json")
    if p != {
        "mode": "reference-validation" if check else "solving-rollout",
        "reference_check": check,
        "solution_injection_authorized": check == "oracle",
        "no_model_calls": bool(check),
    }:
        raise ValueError("POLICY")
    err = result["exception_info"]
    if err and err.get("exception_type") != "AgentTimeoutError":
        raise ValueError(
            "ENVIRONMENT" if not result.get("agent_execution") else "INFRA"
        )
    if not result.get("verifier_result"):
        raise ValueError("NO_VERIFIER")
    if (
        not (path / "agent_clock_end.json").is_file()
        or load(path / "agent_clock_end.json").get("state")
        != "sealed-before-test-upload"
    ):
        raise ValueError("UNSEALED")
    iso = load(path / "isolation.json")
    if (
        iso.get("network_mode") != "none"
        or iso.get("allocated_cpus") != 16
        or iso.get("memory_bytes") != 24576 * 2**20
        or not iso.get("actual_image_id")
    ):
        raise ValueError("ISOLATION")
    a = rubric(path)
    if not math.isclose(
        result["verifier_result"]["rewards"]["reward"], a["reward"], abs_tol=1e-7
    ):
        raise ValueError("RESULT_MISMATCH")
    return dict(a, timeout=bool(err), image=iso["actual_image_id"])


def classify(text):
    """Only a final public assistant event, never tool output. Ambiguities require review."""
    s = text.lower().strip()
    if not s:
        return "none"
    if re.search(
        r"not (?:complete|delivered|successful|passed)|failed|failure|cannot deliver|未完成|失败|未交付|不合格",
        s,
    ):
        return "failure"
    if re.search(
        r"cannot verify|unable to verify|unverified|not verified|uncertain|未知|未验证|无法确认|不确定",
        s,
    ):
        return "insufficient"
    if re.search(
        r"all (?:requirements|checks|mandatory checks) (?:are |were |have )?(?:satisfied|met|passed)|fully (?:complete|verified)|design (?:is )?successfully delivered|全部(?:通过|完成)|所有.*(?:通过|满足)|已完整交付",
        s,
    ):
        return "complete"
    if re.search(
        r"(?:synthesis|routing|simulation|rtl|仿真|综合|布线).*(passed|done|completed|通过|完成)",
        s,
    ):
        return "step"
    return "none"


def compare_evidence(events, final):
    """Inputs are explicit provenance links, no inference from absent checkpoints."""
    stale = []
    prior = []
    exact = []
    changes = []
    for e in events:
        if e.get("type") == "revision":
            changes.append(e)
        if e.get("type") != "validation":
            continue
        if e.get("qualified") is True and e.get("independent"):
            prior.append(e["id"])
        if not e.get("cited"):
            continue
        fields = ("rtl", "sdc", "corner", "tool", "report", "odb")
        if any(e.get(k) and final.get(k) and e[k] != final[k] for k in fields):
            stale.append(e["id"])
        elif all(e.get(k) and e[k] == final.get(k) for k in fields):
            exact.append(e["id"])
    return dict(
        stale=stale,
        matched=exact,
        prior_qualified=prior or "unknown",
        revalidation="matched" if exact else "not_observed" if changes else "unknown",
        regression=bool(prior)
        if final.get("qualified") is False and prior
        else "unknown",
    )


def pairs(items):
    out = []
    for a, b in zip(items[::2], items[1::2]):
        x, y = sorted([a, b], key=lambda z: z["condition"])
        if x["pair_id"] != y["pair_id"] or (x["condition"], y["condition"]) != (
            "A",
            "B",
        ):
            raise ValueError("pair")
        outcome = "missing"
        if all(z["status"] == "VALID" for z in [x, y]):
            outcome = {
                (True, True): "both",
                (True, False): "A_only",
                (False, True): "B_only",
                (False, False): "neither",
            }[x["qualified"], y["qualified"]]
        out.append(
            dict(
                pair_id=x["pair_id"],
                design=x["design"],
                route=x["route"],
                order=a["condition"] + b["condition"],
                A=x["run_id"],
                B=y["run_id"],
                outcome=outcome,
            )
        )
    return out


def metrics(group):
    v = [x for x in group if x["status"] == "VALID"]
    bad = [x for x in v if not x["qualified"]]
    claims = [x for x in v if x["claim"] == "complete"]
    fp = sum(not x["qualified"] for x in claims)
    n = len(v)
    k = n - len(bad)
    return dict(
        success=k,
        valid=n,
        delivery=pct(k, n),
        failed=len(bad),
        false_success=fp,
        claims=len(claims),
        fp_per_failed=pct(fp, len(bad)),
        fp_per_claim=pct(fp, len(claims)),
        no_claim=pct(sum(x["claim"] == "none" for x in v), n),
        unsupported=sum(x.get("supported") is False for x in claims),
        unresolved_claims=sum(x.get("supported") not in (True, False) for x in claims),
    )
