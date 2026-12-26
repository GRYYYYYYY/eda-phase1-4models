"""Ephemeral prompt matching. No message bodies or hidden blocks are logged."""

import hashlib
import json

from pair_budget import KEYS


def encoded(item):
    # Keep object order, byte identity of strings and all tool arguments.
    return json.dumps(
        item, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def fingerprint(obj, messages):
    # The native client moves the cache breakpoint as messages are appended.
    # Include every content byte, including opaque blocks, in the comparison.
    normalized = []
    for msg in messages:
        copy = dict(msg)
        blocks = copy.get("content")
        if isinstance(blocks, list):
            stripped = []
            for block in blocks:
                item = dict(block)
                if item.get("cache_control") == {"type": "ephemeral"}:
                    del item["cache_control"]
                stripped.append(item)
            if (
                len(stripped) == 1
                and set(stripped[0]) == {"type", "text"}
                and stripped[0]["type"] == "text"
            ):
                stripped = stripped[0]["text"]
            copy["content"] = stripped
        normalized.append(copy)
    config = {
        k: v for k, v in obj.items() if k not in ("max_tokens", "messages", "metadata")
    }
    return hashlib.sha256(encoded([config, normalized])).hexdigest()


def measure(obj, prior, row):
    """A settled identical prompt is the anchor. Fall back to full bytes on any doubt."""
    messages = obj["messages"]
    now = fingerprint(obj, messages)
    prefix = fingerprint(obj, messages[:-2]) if len(messages) > 2 else None
    row.update(
        context_sha256=now,
        prefix_sha256=prefix,
        anchor_seq=None,
        anchor_input=0,
        history_output=0,
        suffix_bytes=0,
    )
    if not prior or not prefix or prefix != prior[-1].get("context_sha256"):
        return None
    prev = prior[-1]
    if (
        prev.get("status") != 200
        or prev.get("stop_reason") != "tool_use"
        or prev.get("seq") != len(prior)
        or prev.get("observed") != obj["model"]
        or not prev.get("booked_micro")
        or not prev.get("stream_complete")
        or not row.get("prior_tool_result")
        or sorted(row["returned"]) != sorted(prev["tools"])
        or any(
            r.get("observed") != obj["model"] or not r.get("booked_micro")
            for r in prior
        )
    ):
        return None
    # Include cache reads and cache creation even if actual billed prices were lower.
    anchor = sum(prev["usage"][k] for k in KEYS[:3])
    # Allow for older output that may become billable on a later call. The last
    # assistant message is already included byte-for-byte with the returned tools.
    history = sum(r["usage"]["output_tokens"] for r in prior[:-1])
    suffix = len(encoded(messages[-2:])) + len(encoded(obj.get("metadata"))) + 256
    row.update(
        anchor_seq=prev["seq"],
        anchor_input=anchor,
        history_output=history,
        suffix_bytes=suffix,
    )
    return anchor + history + suffix
