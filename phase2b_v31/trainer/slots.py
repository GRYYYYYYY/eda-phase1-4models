"""Mask raw value bytes in the exact Qwen4 segment, preserving complete prefixes."""
from collections import defaultdict
import json
import math
from pathlib import Path
import re

from .student import canonical, digest, prefix, require

TOOLS = {"CHECK":"check", "DIAGNOSE":"diagnose", "REBUILD":"clean"}
ONLINE = {"W3","W4-R","W4-K","B16-K","P+","P0","O-hard","O-soft"}
STR = re.compile(r'"(?:[^"\\]|\\.)*"')


def parse(raw):
    def unique(items):
        require(len(dict(items)) == len(items), "duplicate key")
        return dict(items)
    a = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(a, dict), "action")
    act, ref = a.get("action"), a.get("evidence_ref")
    require(isinstance(ref,str) and ref and isinstance(act,str), "action fields")
    expected = {"action","evidence_ref"}
    if act in TOOLS:
        require(a.get("tool") == TOOLS[act] and a.get("args") == [], "tool")
        expected.update(("tool","args"))
    elif act == "EDIT":
        require(a.get("path") == "dut.sv" and isinstance(a.get("diff"),str) and a["diff"], "patch")
        expected.update(("path","diff"))
    else:
        require(act in {"SUBMIT","HOLD"}, "verb")
    require(set(a) == expected, "unexpected fields")
    canonical(a).encode()
    return a


def ranges(raw):
    """Only interior bytes of nonempty string values. JSON punctuation never counts."""
    parse(raw)
    spans = []
    # All permitted values are strings or []. No nested objects.
    for match in STR.finditer(raw):
        if raw[match.end():].lstrip().startswith(":"):
            continue
        start = len(raw[:match.start()].encode()) + 1
        spans.append((start, start + len(match.group().encode()) - 2))
    return spans


def active(t, raw, body):
    eligible = []
    spans = ranges(raw)
    data = b"".join(t.model.decode_single_token_bytes(i) for i in body)
    require(data == raw.encode(), "action byte mismatch")
    off = 0
    for pos, token in enumerate(body):
        end = off + len(t.model.decode_single_token_bytes(token))
        if any(left <= off < end <= right for left, right in spans):
            eligible.append(pos)
        off = end
    return eligible


def inspect_attempt(t, sample):
    try:
        raw = sample["text"]
        a = parse(raw)
        idx = active(t, raw, sample["output_ids"])
        h = [sample["entropies"][i] for i in idx]
        require(all(math.isfinite(v) for v in h), "entropy")
        return a, min(1., max(0., sum(h)/len(h))) if h else 1.
    except (ValueError, RecursionError, TypeError):
        return None, 1.


def encode(t, visible, action, limit=2048, candidate=False):
    raw = canonical(action)
    p = prefix(t, visible)
    body = t.tokenize_segment(raw, allow_special=False)
    idx = active(t, raw, body)
    if candidate:
        idx = range(len(body))  # O scores complete action bytes including JSON syntax.
    ids = p + body + [t.eos_id]
    positions = [len(p) + j for j in idx]
    if len(ids) > limit:
        return dict(status="overflow", ids=[], positions=[], prompt_len=len(p))
    return dict(status="ok" if positions else "no_target", ids=ids, positions=positions,
                prompt_len=len(p), action_bytes=len(raw.encode()), action_sha256=digest(action))


def uniform(positions):
    m = len(positions)
    require(positions == sorted(set(positions)), "duplicate target")
    return positions[:] if m <= 64 else [positions[(2*j + 1)*m//128] for j in range(64)]


def read(path):
    with Path(path).open(encoding="utf8") as f:
        for line in f:
            yield json.loads(line)


class Course:
    """Reads only the named A splits. Targets come solely from A's anchor bank."""
    def __init__(self, t, phase, limit, seed):
        from .schedule import plan
        require(phase in {"probe_warmup","probe","warmup","train"}, "phase")
        self.plan, self.phase, self.seed = plan, phase, seed
        prefix_ = "probe_" if phase.startswith("probe") else ""
        self.bank = {}
        for a in read(f"anchor/{prefix_}sft.jsonl"):
            row = encode(t, a["visible"], a["action"], limit)
            require(a["id"] not in self.bank and row["status"] == "ok", "ineligible anchor")
            self.bank[a["id"]] = row
        self.lengths = {i:len(a["positions"]) for i, a in self.bank.items()}
        if phase in {"probe","train"}:
            part = "probe" if phase == "probe" else "online"
            self.rows = {a["id"]:a for a in read(f"data/{part}.jsonl")}
            self.schedule = {a["step"]:a["ids"] for a in read(f"anchor/{prefix_}curriculum.jsonl")
                             if a["seed"] == seed}

    def step(self, number, online):
        order = self.plan(self.lengths, self.seed, number - 1, self.phase)
        plan = [(i, self.bank[i]["positions"][j]) for i,j in order]
        rows = [self.rows[i] for i in self.schedule[number-1]] if online else []
        return plan, rows


def assemble(bank, plan, arm, selected, labels):
    """Each label replaces a prefix of a predetermined slot. O uses weights, not token counts."""
    require(arm in ONLINE | {"S0","W2+"} and set(labels) == set(selected)
            and len(labels) == len(selected), "unselected teacher")
    if arm not in ONLINE:
        require(not selected, "offline dose")
    elif arm == "W3":
        require(sorted(selected) == list(range(8)), "W3 dose")
    else:
        require(sorted(b//4 for b in selected) == [0,1], "sparse dose")
    require(len(plan) == len(set(map(tuple,plan))) == 1024, "plan")
    identities = {i:digest(bank[i]["ids"]) for i in {k for k,_ in plan}}
    require(len({(identities[i],j) for i,j in plan}) == 1024, "duplicate anchor")
    anchors = list(plan)
    teacher, doses = [], {}
    for b in sorted(selected):
        offset = 512 + (b if arm == "W3" else (b//4)*4)*64
        row = labels[b]
        used = 0
        if row.get("status") == "ok":
            if arm in {"O-soft","O-hard"}:
                require(2 <= len(row["candidates"]) <= 4, "candidate count")
                teacher.append(dict(row, source=b, tag=arm))
                used = 64
            else:
                mask = uniform(row["positions"])
                teacher.append(dict(row, source=b, tag="T", use=mask))
                used = len(mask)
            require(used, "empty teacher")
            anchors[offset:offset+used] = [None]*used
        doses[b] = used
    groups = defaultdict(list)
    for item in anchors:
        if item is not None:
            groups[item[0]].append(item[1])
    sft = [dict(bank[key], use=idx, tag="S", source=key) for key,idx in groups.items()]
    require(sum(len(x["use"]) for x in sft) + sum(doses.values()) == 1024, "denominator")
    return sft + teacher, doses
