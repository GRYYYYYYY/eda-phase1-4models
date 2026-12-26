"""Single CO55 exploratory probe authorized directly by the project owner.

This path never writes a reviewed index, settles a bill or approves a pilot.
"""

import hashlib
import json
import time
from decimal import Decimal

import receipts as r
from adapters import IDS

ENDPOINT = "https://router.shengsuanyun.com/api/v1/messages"


def scope(owner, limits):
    fixed = dict(
        kind="project_owner_direct",
        stage="probe",
        channel="ssy",
        requested=IDS["CO55"],
        route="CO55",
        effort="high",
        concurrency=1,
        attempts=1,
        training_use="evaluation_only",
        endpoint=ENDPOINT,
    )
    if (
        any(owner.get(k) != v for k, v in fixed.items())
        or owner.get("approved") is not True
        or any(
            owner.get(k) is not False
            for k in (
                "independent_review",
                "pilot_authorized",
                "allow_retry",
                "allow_fallback",
            )
        )
    ):
        raise r.OutsideScope("CO55 exploratory probe only")
    if owner["budget"] != {k: limits[k] for k in ("unit", "meter", "probe", "total")}:
        raise r.Mismatch("budget changed")
    if (
        limits["unit"] != "CNY"
        or not limits["meter"]
        or not Decimal(0) < r.amount(limits["probe"]) <= r.amount(limits["total"])
    ):
        raise r.Pending("budget")


def check_history(base, limits):
    reserved = settled = Decimal(0)
    for attempt in base.iterdir():
        if not attempt.is_dir():
            continue
        if attempt.name.startswith("probe-CO55-"):
            raise r.OutsideScope("CO55 already attempted")
        if r.state(attempt) != "VERIFIED":
            raise r.Pending("previous attempt unsettled")
        m = r.load(attempt / "start.json")
        if m["stage"] == "probe" and m["route"] == "CO55":
            raise r.OutsideScope("previous probe")
        if m["channel"] == "ssy":
            previous = r.load(attempt / "limits.json")
            if any(previous[k] != limits[k] for k in ("meter", "unit")):
                raise r.Pending("meter changed")
            reserved += r.amount(previous[m["stage"]])
            settled += r.validate(attempt, r.load(attempt / "receipt.json"))
    if max(reserved, settled) + r.amount(limits["probe"]) > r.amount(limits["total"]):
        raise r.Pending("insufficient project budget")


def authorize(base, x, stage, auth):
    import platform_check as pc

    if (
        stage != "probe"
        or x["route"] != "CO55"
        or auth.get("stages") != ["probe"]
        or auth.get("routes") != {"CO55": IDS["CO55"]}
        or auth.get("concurrency") != 1
        or auth.get("approved") is not True
    ):
        raise r.OutsideScope("direct owner scope")
    file = r.PRIVATE / "co55-owner-probe.json"
    if not file.is_file() or file.is_symlink() or file.stat().st_mode & 0o077:
        raise r.MissingReview("owner record unavailable")
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != auth["owner_probe_sha256"]:
        raise r.Mismatch("owner record changed")
    b = auth["channels"]["ssy"]
    owner = json.loads(raw)
    scope(owner, b)
    check_history(base, b)
    link = auth["restricted_bridge"]
    if (
        link.get("endpoint") != ENDPOINT
        or link.get("key_location") != "host_only"
        or b.get("egress_verified") is not True
        or not pc.private_proc()
        or pc.platform_id() != link["target"]
        or pc.network_id(b["netns"]) != link["network"]
    ):
        raise r.Mismatch("restricted deployment required")
    meter = link["meter"]
    if (
        meter["project_scope"] is not True
        or meter["member_unlimited"] is not True
        # The host also checks strict freshness before each POST. The emulated
        # guest clock can lag the host during boot.
        or meter["listed"] is not True
        or not -120 <= time.time() - meter["checked_at"] < 1200
    ):
        raise r.Pending("live project scope required")
    if b.get("remaining") is not None and r.amount(b["remaining"]) < r.amount(
        b["probe"]
    ):
        raise r.Pending("insufficient allowance")
    return dict(
        b,
        target=link["target"],
        network=link["network"],
        authority="project_owner_direct",
        owner_probe_sha256=auth["owner_probe_sha256"],
        independent_review=False,
        restricted_bridge=link,
        exploratory=True,
    )
