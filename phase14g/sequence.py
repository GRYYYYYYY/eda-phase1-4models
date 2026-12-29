"""Deterministic, in-memory Messages SSE for the isolated host stub only.

No HTTP client, command execution, candidate requests, or runtime dependencies.
The host stub owns isolation checks, ingress numbering and captures.
"""
import json

_DOUBLE = (2, 5, 8, 11, 14, 17, 20, 23, 28, 90)
_PROFILES = ("long", "early", "timeout", "compact", "inline", "single", "context")


def _command(ordinal, profile):
    # Unique commands even inside a double. No files, paths, or external input.
    if ordinal == 4 and profile != "inline":
        return "printf '%065000d' 0"
    if ordinal == 41 and profile == "timeout":
        # Pair only with the host's read-only, three-second fixture limit.
        # Never synthesize a timeout signal, status or stderr suffix here.
        return "sleep 12"
    command = f"printf g{ordinal:06d}"
    if ordinal in (1, 19, 35, 76, 104, 135, 172, 206, 230):
        return command + "; exit 1"
    if ordinal in (8, 61, 143, 227):
        return command + "; exit 2"
    if ordinal == 41:
        return command + "; exit 7"
    return command


def _text(n, profile):
    size = 13_200 if n <= 239 else 12_300
    if profile == "early":
        size = 1_610_000 if n <= 2 else 128
    elif profile == "compact":
        size = 128
    header = f"Replay {n:06d}"
    copies, tail = divmod(size - len(header) - 1, 8)
    return header + " neutral" * copies + "." * (tail + 1)


def reply(n: int, model: str, total: int = 260, profile: str = "long") -> bytes:
    """Return one complete synthetic response. The final response has no tools."""
    if type(n) is not int or type(total) is not int or not 1 <= n <= total:
        raise ValueError("response_index")
    if type(model) is not str or not model or profile not in _PROFILES:
        raise ValueError("response_config")
    # Synthetic counters follow the existing fixture. Only the dedicated
    # context control varies them. They are not estimates of actual tokens.
    inputs = 120 + (2_500 * (n - 1) if profile == "context" else 0)
    if inputs > 1_000_000:
        raise ValueError("fixture_usage")
    chunks = []

    def emit(kind, **fields):
        data = json.dumps(dict(type=kind, **fields), separators=(",", ":"))
        chunks.append(f"event: {kind}\ndata: {data}\n\n")

    emit("message_start", message=dict(
        id=f"msg_g_{n:06d}", type="message", role="assistant", content=[],
        model=model, stop_reason=None,
        usage=dict(input_tokens=inputs, cache_creation_input_tokens=0,
                   cache_read_input_tokens=0, output_tokens=1)))
    text = "Replay complete." if n == total else _text(n, profile)
    emit("content_block_start", index=0, content_block=dict(type="text", text=""))
    for pos in range(0, len(text), 16_384):
        emit("content_block_delta", index=0,
             delta=dict(type="text_delta", text=text[pos:pos + 16_384]))
    emit("content_block_stop", index=0)

    if n != total:
        doubles = () if profile == "single" else _DOUBLE
        first = n + sum(t < n for t in doubles)
        for i in range(1, 3 if n in doubles else 2):
            ordinal = first + i - 1
            emit("content_block_start", index=i, content_block=dict(
                type="tool_use", id=f"toolu_g_{ordinal:06d}", name="mcp__eda__run",
                input={}, caller=dict(type="direct")))
            command = json.dumps({"command": _command(ordinal, profile)})
            emit("content_block_delta", index=i,
                 delta=dict(type="input_json_delta", partial_json=command))
            emit("content_block_stop", index=i)

    emit("message_delta", delta=dict(stop_reason="end_turn" if n == total else "tool_use",
                                     stop_sequence=None), usage=dict(output_tokens=12))
    emit("message_stop")
    return "".join(chunks).encode("ascii")
