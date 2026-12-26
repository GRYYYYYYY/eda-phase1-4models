"""Import scoped, sanitized exports with verifiable provenance. Never infer missing provider fields."""

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from adapters import IDS
from core import ROOT, RAW, SLOTS, NA, load, plan, route_ok

PRIVATE = ROOT / "configs/private"
BASE = RAW / "attempts"


class Pending(ValueError):
    pass


class MissingReview(Pending):
    pass


class OutsideScope(Pending):
    pass


class Mismatch(ValueError):
    pass


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reviewed(digest, kind, ch):
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise Pending("missing evidence digest")
    index = PRIVATE / "reviewed.json"
    source = PRIVATE / (digest + ".json")
    if any(
        not p.is_file() or p.is_symlink() or p.stat().st_mode & 0o022
        for p in (index, source)
    ):
        raise Pending("missing or writable evidence")
    meta = load(index).get(digest, {})
    if (
        meta.get("kind") != kind
        or meta.get("channel") != ch
        or not meta.get("reviewer")
        or not meta.get("origin_ref")
    ):
        raise Pending("independent review missing")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise Mismatch("changed evidence")
    return json.loads(data)


def amount(x):
    if type(x) not in (int, float) or not math.isfinite(x) or x < 0:
        raise Pending("meter unavailable")
    return Decimal(str(x))


def version(route):
    return "2.1.355" if route.startswith("C") else "0.179.0"


def validate(p, r):
    m = load(p / "start.json")
    if not (p / "end.json").is_file():
        raise Pending("unfinished attempt")
    limits = load(p / "limits.json")
    ch = m["channel"]
    route = m["route"]
    expected = "ssy" if route.startswith("C") else "chatgpt"
    if limits.get("authority") == "project_owner_direct" and (
        m["stage"] != "probe" or route != "CO55" or ch != "ssy"
    ):
        raise Mismatch("owner receipt outside probe scope")
    if m["stage"] == "pilot":
        slot = next((x for x in SLOTS[:8] if x["run_id"] == m["run_id"]), None)
        if (
            not slot
            or slot["route"] != route
            or slot["user_prompt_sha256"] != m["input_sha256"]
        ):
            raise Mismatch("slot")
    elif m["stage"] != "probe" or m["run_id"] != "probe-" + route:
        raise Mismatch("probe")
    if (
        ch != expected
        or m["attempt"] != p.name
        or m["requested"] != IDS[route]
        or m["canonical_model"] != plan.ROUTES[route][2]
        or m["commit"] != plan.PIN
    ):
        raise Mismatch("start record")
    for k in (
        "attempt",
        "request_id",
        "channel",
        "client_version",
        "observed",
        "provider_model",
        "provider",
        "permission",
        "mixed",
        "fallback",
        "requested",
        "effort_requested",
        "unit",
        "calls",
        "tool_return_verified",
        "proof_ref",
    ):
        if r.get(k) in (None, "", "unknown", NA):
            raise Pending("incomplete " + k)
    if (
        not isinstance(r["provider"], str)
        or not r["provider"].strip()
        or r["provider"].casefold() in ("unknown", "na")
    ):
        raise Pending("unknown provider")
    if type(r.get("infra_confirmed", False)) is not bool:
        raise Mismatch("invalid infra decision")
    if not re.fullmatch(r"[a-zA-Z0-9._:/-]{1,160}", r["request_id"]):
        raise Mismatch("request id")
    if (
        r["channel"] != ch
        or r["attempt"] != p.name
        or r["client_version"] != version(route)
        or not route_ok(m, r)
        or r["unit"] != limits["unit"]
    ):
        raise Mismatch("route or identity")
    if type(r["calls"]) != int or r["calls"] < 1:
        raise Pending("missing calls")
    if (
        r.get("effort_accepted", "unknown") not in (True, "unknown")
        or type(r["tool_return_verified"]) != bool
    ):
        raise Mismatch("tool or effort")
    field, other = ("cost", "subscription") if ch == "ssy" else ("subscription", "cost")
    used = amount(r.get(field))
    if r.get(other, NA) != NA or used > amount(limits[m["stage"]]):
        raise Mismatch("meter or cap")
    if limits.get("authority") == "project_owner_direct":
        from co55_evidence import owner_proof

        proof = owner_proof(p, r, limits)
    else:
        proof = reviewed(r["proof_ref"], "receipt", ch)
    if proof.get("start_sha256") != pin(p / "start.json") or proof.get(
        "end_sha256"
    ) != pin(p / "end.json"):
        raise Mismatch("attempt linkage")
    if proof.get("limits_sha256") != pin(p / "limits.json"):
        raise Mismatch("limits changed")
    trace = p / "public.jsonl"
    if proof.get("trace_sha256") != (pin(trace) if trace.exists() else None):
        raise Mismatch("trace linkage")
    keys = set(load(ROOT / "configs/receipt.example.json"))
    if set(r) - keys:
        raise Mismatch("unexpected fields")
    if {k: v for k, v in r.items() if k != "proof_ref"} != proof.get("record"):
        raise Mismatch("evidence fields")
    if r["tool_return_verified"] and (
        not trace.exists()
        or not any(
            json.loads(l).get("type") == "tool" for l in trace.read_text().splitlines()
        )
    ):
        raise Mismatch("no local tool event")
    if not r["tool_return_verified"] and not r.get("infra_confirmed"):
        raise Pending("tool return unverified")
    for otherfile in p.parent.glob("*/receipt.json"):
        if otherfile.parent == p:
            continue
        other = load(otherfile)
        if other.get("channel") == ch and other.get("request_id") == r["request_id"]:
            raise Mismatch("request reused")
    return used


def state(p):
    if not (p / "end.json").exists():
        return "RUNNING"
    if not (p / "receipt.json").is_file():
        return "PENDING_REVIEW"
    try:
        validate(p, load(p / "receipt.json"))
    except Mismatch:
        return "QUARANTINE"
    except (OSError, KeyError, TypeError, ValueError):
        return "PENDING_REVIEW"
    return "VERIFIED"


def install(p, source):
    """Caller holds the same lock as the launcher. Invalid submissions never replace a record."""
    rec = load(source)
    target = p / "receipt.json"
    if target.exists() and load(target) != rec:
        raise Mismatch("immutable receipt conflict")
    validate(p, rec)
    if target.exists():
        return "DUPLICATE"
    with tempfile.NamedTemporaryFile(dir=p, mode="w") as f:
        json.dump(rec, f, allow_nan=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, target)
    return "IMPORTED"


def authorize(base, x, stage, auth):
    from platform_check import network_id, platform_id

    route = x["route"]
    ch = "ssy" if route.startswith("C") else "chatgpt"
    b = auth["channels"][ch]
    if (
        auth.get("approved") is not True
        or auth.get("concurrency") != 1
        or auth["routes"].get(route) != IDS[route]
    ):
        raise Pending("no grant")
    if stage not in ("probe", "pilot") or stage not in auth.get(
        "stages", ["probe", "pilot"]
    ):
        raise OutsideScope("stage outside approved scope")
    hold = PRIVATE / "credential-hold.json"
    if ch == "ssy" and hold.exists() and load(hold).get("hold") is not False:
        raise Pending("credential rotation required")
    if "owner_probe_sha256" in auth:
        from owner_probe import authorize as direct_probe

        return direct_probe(base, x, stage, auth)
    try:
        grant = reviewed(auth["record"][ch], "grant", ch)
    except Pending as exc:
        raise MissingReview("channel evidence unavailable") from exc
    if (
        grant["limits"] != b
        or grant["routes"].get(route) != IDS[route]
        or amount(grant["expires_at"]) <= Decimal(str(time.time()))
    ):
        raise Pending("stale grant")
    if not grant["meter_ref"] or not b["meter"] or not b["unit"]:
        raise Pending("meter missing")
    if (
        not grant.get("egress_ref")
        or b.get("egress_verified") is not True
        or not b.get("netns")
    ):
        raise Mismatch("unverified egress")
    cap = amount(b[stage])
    if not cap or amount(b["remaining"]) < cap:
        raise Pending("insufficient quota")
    reserved = Decimal(0)
    settled = Decimal(0)
    spent_since_snapshot = Decimal(0)
    for p in base.iterdir():
        if not p.is_dir():
            continue
        if state(p) != "VERIFIED":
            raise Pending("previous attempt unsettled")
        m = load(p / "start.json")
        if m["channel"] != ch:
            continue
        old = load(p / "limits.json")
        if old["unit"] != b["unit"] or old["meter"] != b["meter"]:
            raise Pending("meter changed")
        reserved += amount(old[m["stage"]])
        used = validate(p, load(p / "receipt.json"))
        settled += used
        if old.get("grant_sha256") == auth["record"][ch]:
            spent_since_snapshot += used
    if spent_since_snapshot + cap > amount(b["remaining"]):
        raise Pending("grant balance exhausted")
    if reserved + cap > amount(b["total"]) or settled + cap > amount(b["total"]):
        raise Pending("channel exhausted")
    if not grant.get("credential_review_ref"):
        raise MissingReview("need current credential review")
    if grant.get("target") != platform_id() or grant.get("network") != network_id(
        b["netns"]
    ):
        raise Mismatch("deployment changed")
    print(
        ch,
        stage,
        "cap",
        cap,
        b["unit"],
        "reserved",
        reserved,
        "settled",
        settled,
        "total",
        b["total"],
        flush=True,
    )
    return dict(
        b,
        grant_sha256=auth["record"][ch],
        target=grant["target"],
        network=grant["network"],
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("attempt")
    ap.add_argument("file", type=Path)
    a = ap.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", a.attempt):
        ap.error("attempt id")
    p = BASE / a.attempt
    if p.is_symlink() or not (p / "start.json").is_file():
        ap.error("unknown attempt")
    with (BASE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            print(install(p, a.file))
        except Mismatch as exc:
            raise SystemExit("QUARANTINE " + str(exc)) from None
        except Pending as exc:
            raise SystemExit("PENDING_REVIEW " + str(exc)) from None
        except (OSError, KeyError, TypeError, ValueError):
            raise SystemExit("PENDING_REVIEW malformed or missing evidence") from None


if __name__ == "__main__":
    main()
