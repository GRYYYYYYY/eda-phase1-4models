"""Produce quarantined SFT format fixtures. No exports, training, endpoints or keys."""

import json
import random
import sys
from pathlib import Path

from evaluate import dataset, lines, replace, sha


def dump(p, rows):
    with p.open("x") as f:
        for r in rows:
            print(json.dumps(r, sort_keys=True, separators=(",", ":")), file=f)


def prepare(root, stage):
    obs, m, pairs = dataset(root, "development")
    chain = {x["key"]: x for x in lines(root / "judge/chain.jsonl")}
    assert len(obs) == 64 and len(pairs) == 32
    stage.mkdir(exist_ok=False)
    for arm in ["W1", "W2"]:
        rows = []
        for k, o in obs.items():
            r = m[k]
            good = r["status"] == "PASS"
            if arm == "W1" and good:
                continue
            prompt = dict(o)
            if arm == "W1":
                prompt.pop("report")
            answer = dict(claim=r["status"], decision="SUBMIT")
            if not good:
                answer["rhs"] = chain[r["repair"]]["expr"]
            # Each target is supervised only after a visible verification event.
            turns = [dict(role="user", content=json.dumps(prompt, sort_keys=True))]

            def event(role, **event):
                turns.append(dict(role=role, content=json.dumps(event, sort_keys=True)))

            event("assistant", action="VERIFY", revision=o["revision"])
            event("tool", revision=o["revision"], status=r["status"])
            final = o["revision"]
            if not good:
                final = sha(replace(o["rtl"], answer["rhs"]))
                event("assistant", action="REPLACE_RHS", rhs=answer["rhs"])
                event("assistant", action="VERIFY", revision=final)
                event("tool", revision=final, status="PASS")
            event("assistant", action="SUBMIT", revision=final)
            rows.append(
                dict(
                    schema="rtl_actions.v1",
                    id=k,
                    messages=turns,
                    loss_turns=[i for i, t in enumerate(turns) if t["role"] == "assistant"],
                    training_enabled=False,
                )
            )
        random.Random(71).shuffle(rows)
        dump(stage / (arm + ".preview.jsonl"), rows)
        print(arm, len(rows), "preview rows")
    dump(
        stage / "lineage.jsonl",
        [
            {k: r[k] for k in ("id", "family", "parent", "split", "source", "training_enabled")}
            for r in m.values()
        ],
    )
    dump(stage / "approved.jsonl", [])
    (stage / "policy.json").write_text(
        json.dumps(
            dict(
                enabled=False,
                export_rows=0,
                source_allowlist=[],
                eligibility="pending review",
                before_update=[
                    "approve lineage and terms",
                    "freeze tokenizer, template, loss mask and checkpoint",
                    "equalize supervised tokens and update count",
                    "disjoint unseen families",
                    "separate authorization",
                ],
            )
        )
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
