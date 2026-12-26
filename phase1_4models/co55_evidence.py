"""Read-only reconciliation of the one project-owner-authorized CO55 probe.

A local message ID is not a gateway request ID. Only a provider-side mapping
or a matching gateway response header can link the two. A time/usage search
is for finding the records, never for approving them.
"""

from datetime import datetime, timezone, timedelta
import json
import re
import sys

from adapters import IDS
from core import load
import owner_probe
import receipts
import ssy_billing


def require(condition, reason):
    if not condition:
        raise receipts.Mismatch(reason)


def exchanges(p):
    start = load(p / "start.json")
    limits = load(p / "limits.json")
    require(
        start["stage"] == "probe"
        and start["route"] == "CO55"
        and start["channel"] == "ssy"
        and start["requested"] == IDS["CO55"]
        and start["attempt"] == p.name
        and start["effort"] == "high"
        and limits.get("authority") == "project_owner_direct"
        and limits.get("exploratory") is True
        and limits.get("independent_review") is False,
        "not an owner CO55 probe",
    )
    link = limits["restricted_bridge"]
    require(
        link["key_location"] == "host_only"
        and link["endpoint"] == owner_probe.ENDPOINT
        and link["target"] == limits["target"]
        and link["network"] == limits["network"],
        "deployment",
    )
    posts = sorted(p.glob("post-*.json"))
    require(
        2 <= len(posts) <= 3 and len(posts) == len(list(p.glob("response-*.json"))),
        "incomplete HTTP exchange",
    )
    results = []
    for i in range(1, len(posts) + 1):
        post = load(p / f"post-{i}.json")
        response = load(p / f"response-{i}.json")
        require(
            post["seq"] == i
            and all(response.get(k) == v for k, v in post.items())
            and response["status"] == 200
            and response["sse"] is True
            and response["stream_complete"] is True
            and not response.get("stream_error")
            and response["observed"] in (start["requested"], start["canonical_model"])
            and response["stop_reason"]
            == ("end_turn" if i == len(posts) else "tool_use")
            and response["prior_tool_result"] is (i > 1)
            and response["finished_at"] >= post["sent_at"],
            "inconsistent exchange",
        )
        if results:
            require(
                results[-1]["finished_at"] <= post["sent_at"], "overlapping exchanges"
            )
        results.append(response)
    require(
        any(x.get("returns_success") is True for x in results[1:]),
        "no successful tool return",
    )
    for key in ("body_sha256", "response_sha256"):
        require(len({x[key] for x in results}) == len(results), "duplicate exchange")
    messages = [row["message_sha256"] for row in results if row.get("message_sha256")]
    require(len(set(messages)) == len(messages), "duplicate message reference")
    return results


def lookup(p):
    rows = exchanges(p)

    def stamp(epoch, hours=0):
        return datetime.fromtimestamp(
            epoch, timezone(timedelta(hours=hours))
        ).isoformat(timespec="milliseconds")

    return dict(
        route="CO55",
        model=IDS["CO55"],
        purpose="locate_only",
        accounting_status=receipts.state(p),
        start_time=stamp(rows[0]["sent_at"] - 30, 8),
        end_time=stamp(rows[-1]["finished_at"] + 30, 8),
        messages=[
            dict(
                sequence=r["seq"],
                start_utc=stamp(r["sent_at"]),
                end_utc=stamp(r["finished_at"]),
                usage={
                    k: v
                    for k, v in r["usage"].items()
                    if k
                    in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                        "output_tokens",
                    )
                    and type(v) is int
                },
                gateway_reference_present=bool(r.get("request_refs")),
            )
            for r in rows
        ],
    )


def owner_proof(p, record, limits):
    """Validate the private provider export without creating or consulting reviewer identities."""
    vault = receipts.PRIVATE
    key = record["proof_ref"]
    require(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "proof digest")
    source = vault / (key + ".json")
    decision = vault / "co55-owner-probe.json"
    for f in (source, decision):
        if f.is_symlink() or not f.is_file() or f.stat().st_mode & 0o077:
            raise receipts.Pending("private evidence unavailable")
    require(
        receipts.pin(source) == key
        and receipts.pin(decision) == limits["owner_probe_sha256"],
        "changed owner evidence",
    )
    owner_probe.scope(load(decision), limits)
    proof = load(source)
    require(
        proof.get("kind") == "ssy_owner_probe_receipt"
        and proof.get("owner_probe_sha256") == limits["owner_probe_sha256"]
        and proof.get("independent_review") is False
        and not proof.get("reviewer")
        and isinstance(proof.get("origin_ref"), str)
        and bool(proof["origin_ref"].strip()),
        "incorrect evidence attribution",
    )
    rows = exchanges(p)
    session = proof["session"]
    require(
        session["route"] == "CO55"
        and session.get("complete") is True
        and record.get("tool_return_verified") is True
        and not record.get("infra_confirmed"),
        "incomplete probe evidence",
    )
    # Require the same sanitized representation in the separate recount.
    require(
        isinstance(session.get("request_sha256"), str) and "request_id" not in session,
        "sanitized session key required",
    )
    for page in proof["bill_pages"]:
        require(
            all(
                "request_sha256" in x and "request_id" not in x
                for x in page["data"]["results"]
            ),
            "sanitized bill keys required",
        )
    covered = set()
    for item in session["requests"]:
        i = item.get("sequence")
        require(type(i) is int and 1 <= i <= len(rows), "unmapped call")
        response = rows[i - 1]
        require(
            "request_sha256" in item and "request_id" not in item,
            "sanitized request keys required",
        )
        ref = item["request_sha256"]
        require(
            isinstance(ref, str) and re.fullmatch("[a-f0-9]{64}", ref),
            "bad request digest",
        )
        msg = item.get("message_sha256")
        if "message_sha256" in item:
            require(
                isinstance(msg, str)
                and re.fullmatch("[0-9a-f]{64}", msg)
                and msg == response.get("message_sha256"),
                "message mapping mismatch",
            )
        elif ref not in response.get("request_refs", {}).values():
            raise receipts.Pending("need provider mapping to original response")
        require(
            item.get("provider") == record["provider"]
            and item.get("provider_model") == record["provider_model"]
            and item.get("fallback") is False
            and item.get("mixed") is False
            and response["observed"] == record["observed"],
            "provider route conflict",
        )
        covered.add(i)
    require(covered == set(range(1, len(rows) + 1)), "not all responses accounted for")
    try:
        ssy_billing.reconcile(session, proof["bill_pages"], record)
    except (ssy_billing.ReviewRequired, AttributeError) as exc:
        raise receipts.Mismatch("provider bill mismatch") from exc
    return proof


if __name__ == "__main__":
    import manage

    try:
        (probe,) = manage.previous("probe-CO55")
        print(json.dumps(lookup(probe), indent=2))
    except (KeyError, OSError, TypeError, ValueError):
        sys.exit("CO55 lookup unavailable or inconsistent")
