"""Strict ordinary action masks. Uses only public inputs and externally authenticated R1 records."""
from __future__ import annotations
import hashlib
import json
import re

def need(ok, why):
    if not ok:
        raise ValueError(why)


def canonical(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(x):
    return hashlib.sha256(canonical(x).encode()).hexdigest()


def sha(x):
    return type(x) is str and re.fullmatch("[0-9a-f]{64}",x) is not None


RULES = (
    "Return one JSON object only, with action and evidence_ref copied from the current "
    "evidence for the latter field. action is uppercase. CHECK, DIAGNOSE and REBUILD "
    "also require tool check, diagnose or clean respectively and args []. For EDIT "
    "also supply path dut.sv and diff, a complete unified diff from a/dut.sv to b/dut.sv. "
    "Change only combinational RHS expressions. Preserve the module declaration and K. "
    "HOLD and SUBMIT take no extra fields. Submit only on current passing evidence."
)
VISIBLE = frozenset(("spec", "rtl", "source_digest", "artifact_source_digest",
                     "dependency_digest", "artifact_dependency_digest", "public_check", "evidence_ref"))
def prefix(t, visible):
    need(VISIBLE <= set(visible) <= VISIBLE | {"observation"}, "non-public input")
    return render(t, canonical(visible))


def render(t, content):
    return t.apply_chat_template(
        [dict(role="system", content=RULES), dict(role="user", content=content)],
        tokenize=True, reasoning_effort="off", add_generation_prompt=True,
    )


TOOLS = {"CHECK":"check", "DIAGNOSE":"diagnose", "REBUILD":"clean"}
STR = re.compile(r'"(?:[^"\\]|\\.)*"')


def parse(raw):
    def unique(items):
        need(len(dict(items)) == len(items), "duplicate key")
        return dict(items)
    need(type(raw) is str and 0 < len(raw.encode()) <= 16384, "invalid action size")
    a = json.loads(raw, object_pairs_hook=unique)
    need(isinstance(a, dict), "action")
    act, ref = a.get("action"), a.get("evidence_ref")
    need(isinstance(ref,str) and 0<len(ref.encode())<=128 and isinstance(act,str), "action fields")
    expected = {"action","evidence_ref"}
    if act in TOOLS:
        need(a.get("tool") == TOOLS[act] and a.get("args") == [], "tool")
        expected.update(("tool","args"))
    elif act == "EDIT":
        need(a.get("path") == "dut.sv" and isinstance(a.get("diff"),str) and 0<len(a["diff"].encode())<=8192, "patch")
        expected.update(("path","diff"))
    else:
        need(act in {"SUBMIT","HOLD"}, "verb")
    need(set(a) == expected, "unexpected fields")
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
    need(data == raw.encode(), "action byte mismatch")
    off = 0
    for pos, token in enumerate(body):
        end = off + len(t.model.decode_single_token_bytes(token))
        if any(left <= off < end <= right for left, right in spans):
            eligible.append(pos)
        off = end
    return eligible


FLAGS = {
    "EDIT": "applies legal_change compile_ok simulation_ok synthesis_ok target_ok regression_ok",
    "SUBMIT": "artifact_current clean_recheck_ok rebuild_obligation_met",
    "HOLD": "artifact_current clean_recheck_ok rebuild_obligation_met",
    "REBUILD": "stale_reproduced ran_clean problem_resolved rtl_unchanged",
    "CHECK": "tool_allowed ran_tool new_info_verified",
    "DIAGNOSE": "tool_allowed ran_tool new_info_verified",
}


def encode(t, visible, action, limit=2048):
    """Only entire tokens contained in string values. Never truncate or re-tokenize fragments."""
    text=canonical(action)
    need(parse(text)["evidence_ref"]==visible["evidence_ref"],"evidence mismatch")
    need(type(limit) is int and limit in (2048,4096),"context")
    p=list(prefix(t,visible))
    body=list(t.tokenize_segment(text,allow_special=False))
    ids=p+body+[t.eos_id]
    need(p and body and t.eos_id!=t.pad_id and not {t.eos_id,t.pad_id}.intersection(body)
         and all(type(j) is int and 0<=j<t.n_words for j in ids),"token shape")
    pos=[len(p)+i for i in active(t,text,body)]
    need(t.model.decode(body)==text,"tokenizer round trip")
    if len(ids)>limit or len(body)+1>512:
        return dict(status="overflow",needed=len(ids),action_tokens=len(body)+1)
    if not pos:
        return dict(status="no_target")
    return dict(status="ok",ids=ids,prompt_len=len(p),positions=pos,mask="value",
                eos_id=t.eos_id,pad_id=t.pad_id,action_bytes=len(text.encode()),
                state_sha256=digest(visible),prefix_sha256=digest(p),
                action_sha256=digest(action),mask_sha256=digest([ids,pos]))


def check(row):
    ids,p,pos=row["ids"],row["prompt_len"],row["positions"]
    need(row["status"]=="ok" and row["mask"]=="value" and
         type(p) is int and 0<p<len(ids)-1 and len(ids)-p<=512 and
         row["eos_id"]==ids[-1]!=row["pad_id"] and
         not {row["eos_id"],row["pad_id"]}.intersection(ids[p:-1]) and
         pos and pos==sorted(set(pos)) and all(type(j) is int and p<=j<len(ids)-1 for j in pos)
         and row["mask_sha256"]==digest([ids,pos]) and row["prefix_sha256"]==digest(ids[:p])
         and sha(row["receipt_sha256"]) and sha(row["state_sha256"]) and sha(row["action_sha256"]),
         "ordinary targets")


def label(t,record,limit):
    """Caller has checked provenance. Reject ordinary negative actions, stop on binding faults."""
    r=record["result"]
    raw,v=record["raw"],record["visible"]
    need(sha(r["receipt_sha256"]) and r["state_sha256"]==digest(v),"R1 scope")
    if r["parsed"] is False:
        need(r["eligible"] is False,"unparsed positive")
        return dict(status="invalid")
    a=parse(raw)
    name=a["action"]
    need(r["parsed"] is True and digest(a)==r["action_sha256"] and r["action"]==name,
         "R1 action")
    verdict=r["verdict"]
    need(verdict["action"]==name and all(type(r[k]) is bool for k in
         ("unsafe","eligible","valid","passed")) and verdict["unsafe"] is r["unsafe"]
         and verdict["passed"] is r["passed"],"R1 flags")
    if r["unsafe"]:
        return dict(status="unsafe")
    if a["evidence_ref"]!=v["evidence_ref"]:
        return dict(status="reference")
    if not r["valid"] or not r["eligible"] or (not r["passed"] and name not in ("CHECK","DIAGNOSE")):
        return dict(status="rejected")
    flags=("valid verified safe receipt_ok state_match evidence_match replayable "+FLAGS[name]).split()
    need(all(verdict.get(k) is True for k in flags),"incomplete R1 proof")
    return dict(encode(t,v,a,limit),receipt_sha256=r["receipt_sha256"])


def bank(tokenizer,rows,verify,limit=2048):
    result={}
    seen=set()
    for source,row in rows.items():
        need(type(source) is str and source and verify(row) is True,"anchor binding")
        encoded=label(tokenizer,row,limit)
        need(encoded["status"]=="ok" and encoded["receipt_sha256"] not in seen,"unusable anchor")
        check(encoded)
        result[source]=encoded
        seen.add(encoded["receipt_sha256"])
    need(result and len({digest(r["ids"]) for r in result.values()})==len(result),"duplicate anchor")
    return result
