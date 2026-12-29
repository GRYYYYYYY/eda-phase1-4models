"""G1 history predicates and write-once rejection journal. No transport or authority.

The broker passes body_info's marker-free messages and the ordered prefix of
settled receipts. The final result always needs a separate host evidence check.
"""
import fcntl
import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager

_ASSISTANT = ("text", "thinking", "redacted_thinking", "tool_use")
_TYPES = (*_ASSISTANT, "tool_result")
_STOP = ("tool_use", "end_turn", "max_tokens", "stop_sequence", "pause_turn", "refusal")
_CACHE = {"type": "ephemeral"}
_RESULT = {"type", "tool_use_id", "content", "is_error", "cache_control"}
_MARKER = dict(role="system", content=[], output_config=dict(effort="high"))
_EVENT_FIELDS = frozenset("""
    schema build protocol batch arm attempt session inbound decision receipt tool_ordinal
    stage read_complete declared actual body_sha256 receipts_sha256 receipt_index detail
    prefix_difference reason counts mono durable code
""".split())


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _text_hash(value):
    if type(value) is str:
        try:
            return _sha(value.encode())
        except UnicodeEncodeError:
            pass
    return None


def _get(obj, field):
    return obj.get(field) if type(obj) is dict else None


def _kind(block):
    kind = _get(block, "type")
    return kind if kind in _TYPES else "OTHER"


def _types(blocks):
    return [_kind(b) for b in blocks] if type(blocks) is list else None


def _uncached(block):
    if type(block) is not dict:
        raise ValueError("content_block")
    if "cache_control" not in block:
        return block
    if block["cache_control"] != _CACHE:
        raise ValueError("cache_control")
    return {k: v for k, v in block.items() if k != "cache_control"}


def _contents(message):
    val = _get(message, "content")
    if type(val) is str and _get(message, "role") == "user":
        return [dict(type="text", text=val)]
    return val


def compare_prefix(turns, previous_turns):
    """First structural delta from a verified request. Appended turns are outside the prefix."""
    try:
        return _prefix(turns, previous_turns)
    except (ValueError, TypeError, RecursionError):
        return dict(turn=None, message=None, block=None, predicate="unparsed")


def _prefix(turns, previous_turns):
    # Diagnostics may be called after body_info refused the raw envelope.
    for messages in (turns, previous_turns):
        if type(messages) is list and len(messages) > 1 and _get(messages[1], "role") == "system":
            if messages[1] != _MARKER:
                return dict(turn=None, message=None, block=None, predicate="system_marker")
    if previous_turns is None:
        return None
    if type(turns) is not list or type(previous_turns) is not list:
        return dict(turn=None, message=None, block=None, predicate="unparsed")
    if len(turns) > 1 and turns[1] == _MARKER:
        turns = turns[:1] + turns[2:]
    if len(previous_turns) > 1 and previous_turns[1] == _MARKER:
        previous_turns = previous_turns[:1] + previous_turns[2:]
    for m, prior in enumerate(previous_turns, 1):
        if m > len(turns):
            return dict(turn=None, message=None, block=None, predicate="truncated", expected_message=m)
        now = turns[m - 1]
        where = dict(turn=m // 2 or None, message=m, block=None)
        if any(type(x) is not dict or set(x) != {"role", "content"} for x in (now, prior)):
            return dict(**where, predicate="message_envelope")
        if now["role"] != prior["role"]:
            return dict(**where, predicate="role")
        before, after = _contents(prior), _contents(now)
        if type(before) is not list or type(after) is not list:
            return dict(**where, predicate="message_blocks")
        for j, (a, b) in enumerate(zip(before, after), 1):
            where["block"] = j
            try:
                a, b = _uncached(a), _uncached(b)
            except ValueError as exc:
                return dict(**where, predicate=str(exc))
            if _encode(a) != _encode(b):
                for field in ("type", "name", "id", "input", "tool_use_id", "is_error",
                              "content", "text", "thinking", "signature", "data"):
                    if (field in a) != (field in b) or _encode(a.get(field)) != _encode(b.get(field)):
                        return dict(**where, predicate=field)
                return dict(**where, predicate="block_schema")
        if len(before) != len(after):
            if len(before) < len(after):
                where["block"] = len(before) + 1
                return dict(**where, predicate="added_block")
            where["block"] = None
            return dict(**where, predicate="missing_block", expected_block=len(after) + 1)
    return None


class Fault(ValueError):
    """String form stays compatible with the F5 guard. Only emit closed-vocabulary facts."""

    def __init__(self, code, predicate, *, turn=None, message=None, block=None,
                 tool_ordinal=None, row=None, assistant=None, user=None, expected=None):
        super().__init__(code)
        stop = _get(row, "stop_reason")
        keys = _get(row, "tools")
        at, ut = _types(assistant), _types(user)
        self.detail = dict(
            code=code, predicate=predicate, turn=turn, message=message, block=block,
            tool_ordinal=tool_ordinal,
            stop_reason=stop if stop in _STOP or stop is None else "OTHER",
            key_count=len(keys) if type(keys) is list else None,
            call_count=at.count("tool_use") if at is not None else None,
            user_block_count=len(ut) if ut is not None else None,
            result_count=ut.count("tool_result") if ut is not None else None,
            assistant_types=at, user_types=ut,
            links=_links(assistant, user, keys, _get(row, "commands"), expected),
        )


def _links(assistant, user, keys, commands, expected):
    """Report comparisons, never raw ids, digests, names, labels, paths or content."""
    calls = [(i, b) for i, b in enumerate(assistant, 1) if _kind(b) == "tool_use"
             ] if type(assistant) is list else []
    users = user if type(user) is list else []
    tools = keys if type(keys) is list else []
    facts = []
    for j in range(max(len(calls), len(users), len(tools))):
        pos, call = calls[j] if j < len(calls) else (None, None)
        result = users[j] if j < len(users) else None
        key = tools[j] if j < len(tools) else None
        ident = _get(call, "id")
        digest = _text_hash(_get(_get(call, "input"), "command"))
        cmd = _get(commands, key) if type(key) is str else None
        saved = expected[j] if type(expected) is list and j < len(expected) else None
        entry = dict(
            call_block=pos, user_block=j + 1 if j < len(users) else None,
            key_match=_text_hash(ident) == key if call and type(key) is str else None,
            command_match=digest is not None and digest == cmd if call and cmd is not None else None,
            link_match=type(ident) is str and ident == _get(result, "tool_use_id")
            if call and j < len(users) else None,
            content_match=None, error_match=None,
        )
        if type(saved) is dict and _kind(result) == "tool_result":
            entry["error_match"] = result.get("is_error", False) is saved.get("error")
            if "content" in result:
                try:
                    entry["content_match"] = _sha(_encode(result["content"])) == saved.get("result")
                except (TypeError, ValueError, RecursionError):
                    entry["content_match"] = False
        facts.append(entry)
    return facts


def _prompt(turns):
    if type(turns) is not list or not turns:
        raise Fault("missing prompt", "missing_prompt")
    first = turns[0]
    if _get(first, "role") != "user" or set(first) != {"role", "content"}:
        raise Fault("prompt_envelope", "prompt_envelope", message=1)
    blocks = _contents(first)
    if type(blocks) is not list or len(blocks) != 1 or _kind(blocks[0]) != "text":
        raise Fault("extra prompt", "prompt_count_or_type", message=1)
    try:
        text = _uncached(blocks[0])
    except ValueError:
        raise Fault("cache_control", "prompt_cache", message=1, block=1) from None
    if set(text) != {"type", "text"} or type(text["text"]) is not str:
        raise Fault("prompt_block", "prompt_schema", message=1, block=1)


def tool_returns(turns, records):
    """Check all complete pairs. The caller still runs continuity.history and binding.evidence."""
    _prompt(turns)
    if type(records) is not list:
        raise Fault("changed_receipt", "receipt_list")
    seen = set()
    current = []
    for i, row in enumerate(records, 1):
        if 2 * i >= len(turns):
            raise Fault("turn_order", "missing_pair")
        a, u = turns[2*i-1:2*i+1]
        old = i < len(records)
        following = _get(records[i], "results") if old else None
        current = _pair(i, row, a, u, old, following, seen)
    if len(turns) != 2 * len(records) + 1:
        raise Fault("gap", "extra_messages")
    return current


def _pair(i, row, a, u, old, following, seen):
    assistant, user = _get(a, "content"), _get(u, "content")
    am, um = 2*i, 2*i+1
    offset = len(seen)
    keys = _get(row, "tools")
    commands = _get(row, "commands")
    changed = "changed_history" if old else "changed_assistant"

    def fail(code, predicate, message=None, block=None, j=None):
        ordinal = offset+j if j is not None and type(keys) is list and j <= len(keys) else None
        raise Fault(code, predicate, turn=i, message=message, block=block, tool_ordinal=ordinal,
                    row=row, assistant=assistant, user=user, expected=following)

    if _get(a, "role") != "assistant":
        fail("turn_order", "assistant_role", am)
    if _get(u, "role") != "user":
        fail("turn_order", "user_role", um)
    if set(a) != {"role", "content"}:
        fail("message_envelope", "assistant_envelope", am)
    if set(u) != {"role", "content"}:
        fail("tool_turn", "user_envelope", um)
    if type(assistant) is not list:
        fail("tool_turn", "assistant_blocks", am)
    if type(user) is not list:
        fail("tool_turn", "user_blocks", um)
    calls = []
    for pos, b in enumerate(assistant, 1):
        if _kind(b) == "tool_result":
            fail("tool_turn", "assistant_result", am, pos)
        if _kind(b) == "tool_use":
            calls.append((pos, b))
    if _get(row, "stop_reason") != "tool_use":
        fail("tool_count", "stop_reason")
    if type(keys) is not list or not keys:
        fail("tool_count", "empty_keys" if keys == [] else "key_list")
    if len(calls) != len(keys):
        if len(calls) > len(keys):
            fail("tool_count", "extra_call", am, calls[len(keys)][0])
        fail("tool_count", "missing_call", am)
    if len(user) != len(keys):
        if len(user) < len(keys):
            fail("tool_count", "missing_result", um)
        pos = next((p for p, b in enumerate(user, 1) if _kind(b) != "tool_result"), None)
        if pos:
            fail("tool_count", "extra_user_block", um, pos)
        fail("tool_count", "extra_result", um, len(keys) + 1)

    clean = []
    for pos, b in enumerate(assistant, 1):
        if _kind(b) not in _ASSISTANT:
            fail(changed, "assistant_type", am, pos)
        try:
            clean.append(_uncached(b))
        except ValueError:
            fail("cache_control", "assistant_cache", am, pos)
    current = []
    for j, ((pos, call), block, key) in enumerate(zip(calls, user, keys, strict=True), 1):
        if call.get("name") != "mcp__eda__run":
            fail("tool_link", "tool_name", am, pos, j)
        params = call.get("input")
        if type(params) is not dict or set(params) != {"command"}:
            fail("tool_link", "tool_input", am, pos, j)
        ident = call.get("id")
        if type(key) is not str or not ident or _text_hash(ident) != key:
            fail("tool_link", "call_id", am, pos, j)
        if key in seen:
            fail("tool_link", "duplicate_id", am, pos, j)
        seen.add(key)
        command = _text_hash(params["command"])
        if command is None or _get(commands, key) != command:
            fail("tool_link", "command", am, pos, j)
        if _kind(block) != "tool_result":
            fail("tool_link", "result_type", um, j, j)
        if block.get("tool_use_id") != ident:
            fail("tool_link", "result_id", um, j, j)
        if not set(block) <= _RESULT:
            fail("tool_schema", "result_fields", um, j, j)
        error = block.get("is_error", False)
        if type(error) is not bool:
            fail("tool_schema", "error_type", um, j, j)
        if block.get("cache_control", _CACHE) != _CACHE:
            fail("cache_control", "result_cache", um, j, j)
        content = block.get("content")
        if type(content) not in (str, list):
            fail("tool_content", "result_content", um, j, j)
        try:
            digest = _sha(_encode(content))
        except (ValueError, TypeError, RecursionError):
            fail("tool_content", "result_encoding", um, j, j)
        current.append(dict(tool=key, error=error, result=digest))
    if type(commands) is not dict or set(commands) != set(keys):
        fail("tool_link", "command_set")
    if old:
        if type(following) is not list or len(following) != len(current):
            fail("changed_tool_history", "receipt_results")
        for j, (actual, saved) in enumerate(zip(current, following, strict=True), 1):
            predicate = _mismatch(actual, saved)
            if predicate:
                fail("changed_tool_history", predicate, um, j, j)
    # F5 receipts include this digest. The public standalone probe omits it.
    if "assistant_sha256" in row:
        try:
            digest = _sha(_encode(dict(role="assistant", content=clean)))
        except (ValueError, TypeError, RecursionError):
            fail(changed, "assistant_encoding", am)
        if digest != row["assistant_sha256"]:
            fail(changed, "assistant_digest", am)
    return current


def _mismatch(actual, saved):
    if type(saved) is not dict or set(actual) != set(saved):
        return "receipt_schema"
    if actual["tool"] != saved["tool"]:
        return "receipt_tool"
    if actual["error"] is not saved["error"]:
        return "error_flag"
    if actual["result"] != saved["result"]:
        return "content_digest"
    return None


def host_mismatch(turns, ordinal, observed, expected, records=None):
    """Called on a mismatch at binding.evidence's point of comparison, under its lock."""
    i = len(turns) // 2
    a, u = turns[-2]["content"], turns[-1]["content"]
    j = next((n for n, b in enumerate(u, 1)
              if _text_hash(b.get("tool_use_id")) == observed.get("tool")), None)
    row = records[-1] if records else None
    expected_at = [None] * len(u)
    if j:
        expected_at[j-1] = expected
    raise Fault("visible_result_mismatch", _mismatch(observed, expected) or "host_result",
                turn=i, message=2*i+1, block=j, tool_ordinal=ordinal, row=row, assistant=a,
                user=u, expected=expected_at)


def closed(out):
    """The directory itself seals the attempt, including a crash before first.json."""
    try:
        with _directory(out) as parent:
            try:
                os.stat("g1", dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return False
            return True
    except OSError:
        return True


@contextmanager
def _directory(name, parent=None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _publish(directory, name, raw):
    temp = ".pending-" + uuid.uuid4().hex
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        _link(directory, temp, name)
    finally:
        os.unlink(temp, dir_fd=directory)


def _link(directory, src, dst):
    os.link(src, dst, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    os.fsync(directory)


def _journal_next(directory):
    names = os.listdir(directory)
    numbered = [int(n[:-5]) for n in names if re.fullmatch(r"[0-9]{6,}\.json", n)]
    if "first.json" in names:
        first = os.stat("first.json", dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(first.st_mode):
            raise ValueError("journal_primary")
        if 1 not in numbered:  # Complete a crash between the two links.
            _link(directory, "first.json", "000001.json")
        one = os.stat("000001.json", dir_fd=directory, follow_symlinks=False)
        if not os.path.samestat(first, one) or not stat.S_ISREG(one.st_mode):
            raise ValueError("journal_conflict")
    elif 1 in numbered:
        raise ValueError("journal_conflict")
    # If reservation survived but the primary bytes did not, never promote a retry.
    return max(numbered, default=1) + 1


def _check_event(value):
    # The caller supplies only trusted identifiers and closed enums. Reject
    # accidental substitution of a request, header set or trace at any depth.
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str or key.lower() in {
                "authorization", "headers", "api_key", "x-api-key", "messages", "metadata",
                "user_id", "prompt", "command", "input", "content", "text", "thinking",
                "signature", "body", "raw", "path", "stdout", "stderr", "tool_use_id",
            }:
                raise ValueError("journal_field")
            _check_event(item)
    elif type(value) in (list, tuple):
        for item in value:
            _check_event(item)
    elif type(value) is str:
        if (not re.fullmatch(r"[-A-Za-z0-9_.: ]{1,256}", value)
                and value != "missing/linked file") or value.lower().startswith("bearer "):
            raise ValueError("journal_string")
    elif value is not None and type(value) not in (bool, int, float):
        raise ValueError("journal_type")


def record(out, event):
    """Append a pre-redacted, trusted observation. Caller already holds a durable deny.

    No implicit recovery on error. Propagate all I/O failures to the enclosing
    fail-closed handler, including failures before we can create the directory.
    """
    with _directory(out) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        try:
            os.mkdir("g1", mode=0o700, dir_fd=parent)
        except FileExistsError:
            primary = False
        else:
            primary = True
            os.fsync(parent)
        with _directory("g1", parent) as directory:
            if primary:  # Some private scratch roots inherit setgid.
                os.fchmod(directory, 0o700)
            mode = os.fstat(directory)
            if mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) != 0o700:
                raise PermissionError("journal_permissions")
            if (type(event) is not dict or event.get("schema", "g1") != "g1"
                    or not event.keys() <= _EVENT_FIELDS):
                raise ValueError("journal_schema")
            _check_event(event)
            # An earlier call can have failed even before mkdir (e.g. EACCES).
            # The external durable stop is then the only surviving evidence.
            if any(event.get(k) == "already_closed" for k in ("code", "reason", "stage")):
                primary = False
            index = 1 if primary else _journal_next(directory)
            item = dict(event, schema="g1", event_index=index, primary=primary)
            name = f"{index:06d}.json"
            _publish(directory, "first.json" if primary else name, _encode(item))
            if primary:
                _link(directory, "first.json", name)
            os.fsync(directory)
            return item
