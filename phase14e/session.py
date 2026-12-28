"""Client continuity after authentication. A new empty journal has no prior anchor."""

import json
import re
from . import tool_binding as binding
from .contract import check, read, h, enc


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "duplicate_key")
    return obj


def parse(data):
    return json.loads(
        data,
        object_pairs_hook=unique,
        parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite")),
    )


def client_scope(req, ident):
    # Parse the JSON inside user_id with the same duplicate-key checks as the outer request.
    meta = req.get("metadata")
    check(
        isinstance(meta, dict)
        and set(meta) == {"user_id"}
        and isinstance(meta["user_id"], str),
        "client_metadata",
    )
    uid = parse(meta["user_id"])
    check(
        isinstance(uid, dict)
        and set(uid) == {"session_id", "device_id", "account_uuid", "cc_entrypoint"}
        and all(type(x) is str for x in uid.values()),
        "client_metadata",
    )
    sid = uid["session_id"]
    check(
        re.fullmatch(
            "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", sid
        )
        and re.fullmatch("[0-9a-f]{64}", uid["device_id"])
        and uid["cc_entrypoint"],
        "client_metadata",
    )
    # Bind the entire original serialized user_id (including non-session fields) to this start.
    return h(enc(["phase14e-cli-v1", ident, meta]))


def check_anchor(self, scope):
    if not self.prev:
        check(
            not self.file(1, "post").exists() and not self.file(1, "body").exists(),
            "unexpected_first",
        )
        return
    first = self.prev[0]
    original = binding.regular(self.file(1, "body")).read_bytes()
    doc = read(binding.regular(self.file(1, "post")))
    check(
        first["identity"] == doc["identity"] == self.ident
        and doc["seq"] == first["seq"] == 1
        and doc["body_sha256"] == first["body_sha256"] == h(original)
        and first["client_scope_sha256"] == doc["client_scope_sha256"] == scope
        and client_scope(parse(original.decode("utf8")), self.ident) == scope
        and read(binding.regular(self.file(1, "receipt"))) == first,
        "client_anchor_changed",
    )


def verify_client(book, data):
    """Only the metadata portion of the broker. Run under session_lock."""
    check(type(data) is bytes and 0 < len(data) <= binding.tx.REQUEST, "request_bounds")
    scope = client_scope(parse(data.decode("utf8")), book.ident)
    check(
        not book.prev or book.prev[0]["client_scope_sha256"] == scope,
        "client_session_changed",
    )
    check_anchor(book, scope)
    return scope
