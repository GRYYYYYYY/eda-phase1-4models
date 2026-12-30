"""Offline Messages validation extracted from the Phase 1.4I candidate.

Takes an already captured SSE byte string. This subset has no transport, persistence,
account access, command runner, or ability to resume a session.
"""

import hashlib
import json

MODEL = "anthropic/claude-opus-5.5"


def check(test, msg):
    if not test:
        raise ValueError(msg)


def enc(obj):
    return json.dumps(
        obj, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def h(b):
    return hashlib.sha256(b).hexdigest()


KEYS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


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


_FIELDS = {
    ("text", "text_delta"): "text",
    ("thinking", "thinking_delta"): "thinking",
    ("thinking", "signature_delta"): "signature",
    ("tool_use", "input_json_delta"): "partial_json",
}

_CONTENT = frozenset(_FIELDS.values()) | {
    "input",
    "command",
    "content",
    "content_block",
    "data",
    "index",
    "id",
    "tool_use_id",
    "name",
    "caller",
    "stop_reason",
    "usage",
    "model",
    "delta",
    "tool_use",
    "tool_result",
    "role",
    "message",
    "error",
    "citations",
}


def fragment(block_type, delta):
    """Select the sole payload field. Scalar annotations never enter the digest.

    Fail closed on ambiguous payloads, nested additions and unknown operations.
    The full original bytes, including metadata, are bound by response_sha256.
    """
    check(type(delta) is dict and type(delta.get("type")) is str, "block_delta")
    field = _FIELDS.get((block_type, delta["type"]))
    check(field and type(delta.get(field)) is str, "block_delta")
    for key, value in delta.items():
        if key in ("type", field):
            continue
        check(
            key not in _CONTENT
            and (value is None or type(value) in (int, float, bool)),
            "block_delta",
        )
    return field


def assistant(frames, parse):
    """Reconstruct the signed assistant in stream order, keeping only a digest.

    A supported block has an unambiguous representation in the next Messages
    request. Unknown events, partial inputs and unfinished blocks are refused.
    """
    blocks = []
    active = None
    started = stopped = final = False
    for event in frames:
        kind = event["type"]
        if kind == "ping":
            continue
        check(not stopped, "stream_tail")
        if kind == "message_start":
            msg = event["message"]
            check(
                not started
                and msg.get("role", "assistant") == "assistant"
                and msg.get("content", []) == [],
                "stream_start",
            )
            started = True
            continue
        check(started, "stream_start")
        if kind == "message_stop":
            check(final and active is None, "stream_stop")
            stopped = True
            continue
        if kind == "message_delta":
            check(active is None and not final, "stream_delta")
            final = bool(event["delta"].get("stop_reason"))
            continue
        check(
            not final
            and type(event.get("index")) is int
            and event["index"] == len(blocks),
            "stream_index",
        )
        if kind == "content_block_start":
            check(active is None, "block_overlap")
            active = dict(event["content_block"])
            block_type = active["type"]
            check(
                block_type in ("text", "thinking", "redacted_thinking", "tool_use"),
                "block_type",
            )
            fragments = {}
        elif kind == "content_block_delta":
            check(active is not None, "block_missing")
            delta = event["delta"]
            field = fragment(block_type, delta)
            fragments.setdefault(field, []).append(delta[field])
        else:
            check(kind == "content_block_stop" and active is not None, "block_stop")
            for field, parts in fragments.items():
                if field == "partial_json":
                    check(active.get("input", {}) == {}, "ambiguous_input")
                    active["input"] = parse("".join(parts))
                else:
                    active[field] = active.get(field, "") + "".join(parts)
            if block_type == "tool_use":
                if "caller" in active:
                    check(active.pop("caller") == {"type": "direct"}, "tool_caller")
                check(
                    isinstance(active.get("input"), dict)
                    and set(active["input"]) == {"command"},
                    "tool_input",
                )
            blocks.append(active)
            active = None
    check(started and stopped, "stream_incomplete")
    return h(enc(dict(role="assistant", content=blocks)))


def metered(frames):
    # Only these two event sources own cumulative vendor usage.
    initial = final = None
    for event in frames:
        t = event["type"]
        msg = event.get("message") or {}
        check(t == "message_start" or "usage" not in msg, "unexpected_usage")
        check(t == "message_delta" or "usage" not in event, "unexpected_usage")
        if t == "message_start":
            check(initial is None, "incomplete_stream")
            initial = msg.get("usage")
        elif t == "message_delta":
            check(
                final is None
                and initial is not None
                and event["delta"].get("stop_reason"),
                "incomplete_stream",
            )
            final = event.get("usage")
        else:
            continue
        z = initial if t == "message_start" else final
        check(type(z) is dict and "output_tokens" in z, "incomplete_stream")
        check(
            all(type(z[k]) is int and z[k] >= 0 for k in KEYS if k in z),
            "invalid_usage",
        )
        if t == "message_start":
            check(all(k in z for k in KEYS), "incomplete_stream")
        # Optional vendor breakdowns are reviewed from .capture after seal.
        # nominal() and settlement use only the four cumulative counters.
    check(initial is not None and final is not None, "incomplete_stream")
    check(
        all(
            k not in final or k in initial and final[k] == initial[k] for k in KEYS[:3]
        ),
        "usage_changed",
    )
    check(
        0 < final["output_tokens"]
        and initial["output_tokens"] <= final["output_tokens"],
        "usage_regressed",
    )
    return {k: final[k] if k == "output_tokens" else initial[k] for k in KEYS}


def summarize(wire):
    frames = [
        parse(x[5:])
        for x in wire.splitlines()
        if x.startswith(b"data:") and x[5:].strip() != b"[DONE]"
    ]
    chunks = {}
    stop = None
    mid = None
    seen = 0
    for x in frames:
        typ = x.get("type")
        check(typ != "error", "stream_error")
        if typ == "message_start":
            seen += 1
            m = x["message"]
            mid = m["id"]
            check(m["model"] == MODEL and mid, "response_model")
        if typ == "content_block_start":
            b = x["content_block"]
            if b["type"] == "tool_use":
                check(b["name"] == "mcp__eda__run", "external_tool")
                chunks[x["index"]] = [b["id"], b.get("input"), []]
        if typ == "content_block_delta" and x["delta"]["type"] == "input_json_delta":
            chunks[x["index"]][2].append(x["delta"]["partial_json"])
        if typ == "message_delta" and x["delta"].get("stop_reason"):
            stop = x["delta"]["stop_reason"]
    usage = metered(frames)
    check(
        seen == 1
        and frames[-1]["type"] == "message_stop"
        and stop
        and set(usage) == set(KEYS),
        "incomplete_stream",
    )
    commands = {}
    for ident, args, parts in chunks.values():
        key = h(ident.encode())
        check(key not in commands, "reused_tool")
        # Invalid tool input is delivered unmodified to the CLI, not repaired.
        try:
            payload = parse("".join(parts)) if parts else args
            cmd = payload["command"]
            commands[key] = h(cmd.encode())
        except (ValueError, TypeError, AttributeError, KeyError):
            commands[key] = None
    check(stop != "tool_use" or bool(commands), "missing_tool")
    check(not commands or stop == "tool_use" and all(commands.values()), "invalid_tool")
    check(
        sum(f.get("type") == "message_stop" for f in frames) == 1, "incomplete_stream"
    )
    opened = [f["index"] for f in frames if f.get("type") == "content_block_start"]
    ended = [f["index"] for f in frames if f.get("type") == "content_block_stop"]
    check(opened == ended and len(set(opened)) == len(opened), "block_incomplete")
    return dict(
        stream_complete=True,
        observed=MODEL,
        message_sha256=h(mid.encode()),
        stop_reason=stop,
        usage=usage,
        tools=list(commands),
        commands=commands,
        response_sha256=h(wire),
        assistant_sha256=assistant(frames, parse),
    )
