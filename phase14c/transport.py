"""Frozen local transport limits and a standalone request framing check."""

import hashlib
import json

VERSION = "p14c-buffered-sse-1"
REQUEST = 4 * 1024**2
RESPONSE = 3_000_000
OUT = 32_768
CONTEXT = 1_000_000
SOCKET_IDLE = 540
FIRST = 2.0
PULSE = 12.0
WRITE_TIMEOUT = 15.0
SOLVE = 57_600


def settings():
    return dict(
        version=VERSION,
        request_bytes=REQUEST,
        response_bytes=RESPONSE,
        output_tokens=OUT,
        context_tokens=CONTEXT,
        solve_seconds=SOLVE,
        upstream_idle_s=SOCKET_IDLE,
        downstream_initial_s=FIRST,
        downstream_interval_s=PULSE,
        downstream_write_timeout_s=WRITE_TIMEOUT,
        delivery="sse_comments_then_verified_original",
        client_timeout_ms=600000,
        fixture_only=True,
    )


def digest():
    return hashlib.sha256(
        json.dumps(settings(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def closed(p):
    return any(
        (p / k).exists()
        for k in ["sealed", "closed.json", "client-ended.json", "trial/agent_clock_end.json"]
    )


def read_body(headers, stream):
    """Offline extraction of the HTTP byte guard. No parsing or reserialization."""
    sizes = headers.get_all("Content-Length") or []
    if headers.get_all("Transfer-Encoding") or len(sizes) != 1:
        raise ValueError("framing")
    value = sizes[0]
    if not (value.isascii() and value.isdecimal() and len(value) <= 12):
        raise ValueError("length")
    size = int(value)
    if not 0 < size <= REQUEST:
        raise ValueError("input_cap")
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("truncated_request")
    return data
