"""Offline CO55 reservation comparison. Read only accounting fields, never prompts."""

import json
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def compare(folder):
    ledger = folder / "attempts" / read(folder / "B/binding.json")["attempt"]
    rows = []
    emitted = 0
    last = None
    for seq in range(1, len(list(ledger.glob("response-*.json"))) + 1):
        row = read(ledger / f"response-{seq}.json")
        post = ledger / f"post-{seq}.json"
        sent = post.exists()
        if sent:
            assert all(row[k] == v for k, v in read(post).items())
            assert row["stream_complete"] and row["status"] == 200
        else:
            assert "sent_at" not in row and row["closed_reason"] == "slot_budget"
        assert row["seq"] == seq
        bound = row["input_bytes"]
        if row["anchor_seq"] is not None:
            assert last and row["prefix_sha256"] == last["context_sha256"]
            assert row["anchor_seq"] == seq - 1
            assert row["anchor_input"] == rows[-1]["input_used"]
            assert row["history_output"] == emitted - rows[-1]["output_used"]
            assert row["suffix_bytes"] >= 256
            bound = min(bound, row["anchor_input"] + row["history_output"] + row["suffix_bytes"])
        bound += 4096
        assert bound == row["input_limit"]
        cap = row["max_output"]
        hold = bound * 56 + cap * 140 + 10000
        assert hold == row["slot_reserve_micro"]
        free = 48000000 - row["prior_guard_micro"]
        assert (hold <= free) == sent
        old = (row["input_bytes"] + 4096) * 56 + cap * 140 + 10000
        minimum = old - (cap - 8192) * 140
        entry = dict(
            seq=seq, sent=sent, anchor=row["anchor_seq"], output_cap=cap,
            bytes=row["input_bytes"], input_limit=bound,
            old_micro=old, old_at_8192_micro=minimum, new_micro=hold,
            signed_headroom_micro=free - hold, slot_free_before_micro=free,
            old_denies_all=minimum > free,
        )
        if sent:
            u = row["usage"]
            used = sum(u[k] for k in ("input_tokens", "cache_read_input_tokens",
                                      "cache_creation_input_tokens"))
            assert used <= bound and u["output_tokens"] <= cap
            entry.update(input_used=used, output_used=u["output_tokens"])
            emitted += u["output_tokens"]
        rows.append(entry)
        last = row
    return rows


if __name__ == "__main__":
    import sys

    if not __debug__:
        raise RuntimeError("checks are required")
    print(json.dumps(compare(Path(sys.argv[1])), indent=2))
