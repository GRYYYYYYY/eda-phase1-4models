"""Read-only gate for W1/W2 manifests. Does not train, approve or export."""

import collections
import hashlib
import json
import sys
from pathlib import Path

from evaluate import dataset, lines, unique


def check(root, stage, ledger=None):
    rule = json.loads((stage / "policy.json").read_text())
    allow = set(rule["source_allowlist"])
    approved = unique(lines(stage / "approved.jsonl"))
    known, meta, _ = dataset(root, "development")
    arms = {a: unique(lines(stage / (a + ".preview.jsonl"))) for a in ["W1", "W2"]}
    why = ["public calibration fixtures only"]
    if not rule["enabled"]:
        why.append("disabled")
    if not approved:
        why.append("no signed-off IDs")
    if not ledger:
        why.append("missing actual loss-token ledger and update schedule")
    if ledger:
        plan = json.loads(Path(ledger).read_text())
        for tag in (
            "model_revision",
            "tokenizer_sha256",
            "template_sha256",
            "toolchain_sha256",
            "arm_budget",
            "optimizer",
            "seed",
            "update_steps",
            "supervised_tokens",
        ):
            if not plan.get(tag):
                why.append("missing " + tag)
        signatures = []
        for arm, items in arms.items():
            steps = collections.Counter()
            for r in plan[arm]:
                k = r["id"]
                perm = approved.get(k, {})
                if (
                    k not in items
                    or k not in known
                    or meta[k]["source"] not in allow
                    or perm.get("review") != "approved"
                    or perm.get("parent") != meta[k]["parent"]
                ):
                    why.append("lineage or permission gate")
                    break
                h = hashlib.sha256(
                    json.dumps(items[k], sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
                if (
                    perm.get("sha256", {}).get(arm) != h
                    or r["loss_turn"] not in items[k]["loss_turns"]
                    or type(r["loss_tokens"]) != int
                    or r["loss_tokens"] <= 0
                ):
                    why.append("digest or loss mask")
                    break
                steps[r["step"]] += r["loss_tokens"]
            if (
                sorted(steps) != list(range(1, plan["update_steps"] + 1))
                or sum(steps.values()) != plan["supervised_tokens"]
            ):
                why.append("steps or token count")
            signatures.append(steps)
        if signatures[0] != signatures[1]:
            why.append("unmatched loss tokens per step")
    return dict(
        eligible_for_human_review=not why,
        approved_ids=len(approved),
        reasons=sorted(set(why)),
        starts_training=False,
    )


if __name__ == "__main__":
    d = check(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
    print(json.dumps(d))
    sys.exit(0 if d["eligible_for_human_review"] else 2)
