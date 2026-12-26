"""Read-only reconciliation of a reviewed SSY request list and gatewaybill export.

No network, raw log output, credential handling, grant creation or receipt import.
A bill is not evidence of tool return, effort, upstream identity or lack of fallback.
"""

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys

from adapters import IDS
from core import plan


class ReviewRequired(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise ReviewRequired(reason)


def fingerprint(request_id):
    require(
        isinstance(request_id, str) and bool(request_id.strip()), "request_id_missing"
    )
    return hashlib.sha256(request_id.encode()).hexdigest()


def identify(row):
    key = row.get("request_sha256")
    if "request_id" in row:
        computed = fingerprint(row["request_id"])
        require("request_sha256" not in row or key == computed, "request_id_conflict")
        key = computed
    require(
        isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key),
        "request_digest_missing",
    )
    return key


def reconcile(session, pages, receipt=None):
    """Compare two independent lists, including any retries. Amounts stay in memory."""
    route = session["route"]
    require(route in ("CO55", "CF52"), "unsupported_route")
    expected = session["requests"]
    require(isinstance(expected, list) and expected, "session_requests_missing")
    wanted = {identify(row) for row in expected}
    require(len(wanted) == len(expected), "session_duplicate")
    seen = set()
    page_numbers = set()
    total_units = 0
    for page in pages:
        require(
            type(page.get("code")) is int and page["code"] == 0, "api_business_error"
        )
        data = page["data"]
        require(data.get("list_type") == "bill", "text_bills_required")
        number = data.get("page")
        require(type(number) is int and 1 <= number <= len(pages), "page_range")
        require(number not in page_numbers, "page_duplicate")
        page_numbers.add(number)
        require(
            type(data.get("total_pages")) is int and data["total_pages"] == len(pages),
            "pages_incomplete",
        )
        require(
            type(data.get("total")) is int and data["total"] == len(wanted),
            "request_count_conflict",
        )
        require(isinstance(data["results"], list), "bill_rows_missing")
        for item in data["results"]:
            ident = identify(item)
            require(ident in wanted, "unrelated_request")
            require(ident not in seen, "repeated_bill")
            seen.add(ident)
            require(item.get("record_type") == "bill", "wrong_record_type")
            require(item.get("is_byok") is False, "non_platform_billing")
            require(
                item.get("model_name") in (IDS[route], plan.ROUTES[route][2]),
                "model_unresolved",
            )
            units = item.get("display_total_amount")
            require(type(units) is int and units >= 0, "amount_unavailable")
            total_units += units
    require(seen == wanted, "session_incomplete")
    # Integer gatewaybill amounts are in units of 1e-7 CNY, not yuan or tokens.
    cost = Decimal(total_units).scaleb(-7)
    if receipt is not None:
        require(
            receipt.get("channel") == "ssy" and receipt.get("unit") == "CNY",
            "unit_mismatch",
        )
        require(receipt.get("requested") == IDS[route], "route_mismatch")
        require(
            isinstance(session.get("attempt"), str)
            and session["attempt"]
            and session["attempt"] == receipt.get("attempt"),
            "attempt_mismatch",
        )
        require(
            identify(session) == fingerprint(receipt.get("request_id")),
            "session_mismatch",
        )
        require(
            type(receipt.get("calls")) is int and receipt["calls"] == len(wanted),
            "calls_mismatch",
        )
        raw = receipt.get("cost")
        require(
            type(raw) in (Decimal, float, int) and Decimal(str(raw)) == cost,
            "cost_mismatch",
        )
        require(receipt.get("subscription", "NA") == "NA", "cross_channel")
    return len(wanted), cost


def read(p):
    require(
        p.is_file() and not p.is_symlink() and not p.stat().st_mode & 0o077,
        "private_files_required",
    )
    return json.loads(p.read_bytes(), parse_float=Decimal)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("pages", type=Path, nargs="+")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    try:
        n, _ = reconcile(
            read(args.session),
            [read(p) for p in args.pages],
            read(args.receipt) if args.receipt else None,
        )
    except ReviewRequired as e:
        print("REVIEW_REQUIRED", str(e))
        return 1
    except (OSError, TypeError, ValueError, KeyError, AttributeError, ArithmeticError):
        print("REVIEW_REQUIRED unreadable_or_invalid_data")
        return 1
    print(
        "BILL_ROWS_MATCHED",
        n,
        "receipt_cost_compared",
        bool(args.receipt),
        "bill_only_route_and_session_evidence_required",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
