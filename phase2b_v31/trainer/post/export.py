"""Read only committed evidence. Publish private adapter files and a technical index for M."""
from dataclasses import asdict
import fcntl
import math
from pathlib import Path
import random

from .. import run
from ..online import D_ARMS, stream
from ..store import load_json, once, read_tensor
from ..student import canonical, checksum, digest, fingerprint, require
from .plan import B16, MAIN, O, P


def _event(recipe, event, index, prior, elapsed):
    metrics = event["metrics"]
    counts = metrics["counts"]
    key = recipe.key(index, prior)
    require(all(event[k] == v for k, v in key.items()) and metrics["iteration"] == index and
            digest([recipe.base_sha256, metrics["before"]]) == prior and
            digest([recipe.base_sha256, metrics["after"]]) == event["policy_after"] != prior,
            "broken policy or optimizer chain")
    require(not metrics["nonfinite"] and metrics["lam"] == 1 and metrics["backward_tokens"] > 0 and
            math.isfinite(event["elapsed_s"]) and event["elapsed_s"] >= elapsed and
            math.isfinite(metrics["preclip"]) and 0 < metrics["postclip"] <= 1.00001,
            "step measurement")
    arm, blocks = recipe.arm, event["blocks"]
    expected = 0 if arm in ("S0", "W2+") else 8 if arm == "W3" else 2
    scores = event["scores"]
    require(len(blocks) == expected == len(set(event["selected"])) == len(event["selected"])
            and {b["id"] for b in blocks} == set(event["selected"]) and
            event["sites"] == len(scores) == (8 if expected else 0) and
            all(math.isfinite(v) and 0 <= v <= 1 for v in scores), "selection dose")
    if expected:
        random_draw = random.Random(stream("draw", recipe.seed, index))
        critical = [max(range(start, start + 4), key=scores.__getitem__) for start in (0, 4)]
        chosen = (list(range(8)) if arm == "W3" else [random_draw.randrange(4),
                  random_draw.randrange(4, 8)] if arm == "W4-R" else critical)
        require(event["selected"] == chosen, "selection replay")
    total = 0
    for b in blocks:
        used = b["slot_weight"] if arm in O else b["targets"]
        require(type(used) is int and 0 <= used <= 64 and (not used or b["accepted"] is True)
                and (arm not in O or used in (0, 64)), "replacement slot")
        if b["send_seq"] is None:
            require(arm not in D_ARMS or (used == 0 and not b["accepted"] and b["reason"]),
                    "unsent block counted")
        else:
            require(arm in D_ARMS and b["send_seq"] > event["selection_seq"],
                    "teacher access out of order")
        total += used
    require(event["sft"] == counts["sft"] == 1024-total and
            counts["candidate_weight"] == (total if arm in O else 0) and
            counts["teacher_tokens"] == (0 if arm in O else total) and
            event["effective"] == bool(total), "target accounting")
    return event["policy_after"], event["elapsed_s"]


def checked_head(root, recipe):
    recipe.validate()
    folder = root / "checkpoints" / run.path_for(recipe)
    initial = load_json(folder/"start.json")
    head = load_json(folder/"commit.json")
    step = head["step"]
    require(initial["recipe"] == asdict(recipe) and initial["started_ns"] == head["started_ns"]
            and head["bind"] == digest(asdict(recipe)) and 0 < step <= recipe.steps
            and len(head["events"]) == step and head["file"] == f"slot{step%2}.pt", "head binding")
    prior = digest([recipe.base_sha256, recipe.origin_sha256])
    last_tau = None
    elapsed = 0
    effective_thirds = set()
    for n, event in enumerate(head["events"], 1):
        prior, elapsed = _event(recipe, event, n, prior, elapsed)
        if recipe.tau and elapsed <= recipe.tau:
            last_tau = n
        third = (n-1)*3//recipe.steps
        if n in {1, recipe.steps//2, recipe.steps} or event["effective"] and third not in effective_thirds:
            require(event.get("audit_sha256"), "missing audit record")
        if event["effective"]:
            effective_thirds.add(third)
    require(head["tau_step"] == last_tau and prior == digest([recipe.base_sha256, head["fingerprint"]])
            and head["events"][-1]["checkpoint_sha256"] == head["sha256"]
            and checksum(folder/head["file"]) == head["sha256"], "tau or latest checkpoint mismatch")
    return head


def _matrix_fields(e):
    return {k:e[k] for k in ("lock_sha256", "seed", "arm", "step", "teacher", "policy_before",
        "policy_after", "sites", "selected", "scores", "selection_seq", "blocks", "sft")}


class Exports:
    def _binding(self):
        require(self.lock and self.s0, "final protocol must bind S0 first")
        expected = dict(lock_sha256=self.lock, s0_sha256=self.s0["s0_sha256"],
                        s0_receipt_sha256=checksum(self.work/"s0.json"), plan_sha256=self.plan.sha256)
        require(load_json(self.work/"lock.json") == expected and load_json(self.work/"s0.json") == self.s0,
                "protocol or S0 receipt drift")

    def recipe(self, arm, seed=17):
        self._binding()
        if arm == "S0":
            self.plan.length(arm, seed)
            return run.Recipe(**self.s0["recipe"])
        base = run.identity(dict(self.manifest, precision="B16")) if arm == B16 else self.low
        return self.plan.recipe(arm, seed, base, self.s0["s0_sha256"], self.lock)

    def _verified(self, recipe, head, step):
        require(type(step) is int and 1 <= step <= head["step"], "uncommitted endpoint")
        event = head["events"][step-1]
        path = self.root / "checkpoints" / run.path_for(recipe) / "verified" / f"{step}.pt"
        data = read_tensor(path, event["checkpoint_sha256"])
        require(data["step"] == step and data["bind"] == head["bind"] and
                data["fingerprint"] == fingerprint(data["weights"]) == event["metrics"]["after"]
                and digest([recipe.base_sha256, data["fingerprint"]]) == event["policy_after"],
                "durable endpoint identity")
        return data

    def _adapter(self, recipe, head, step):
        if step is None:
            return None
        from safetensors.torch import load_file
        data = self._verified(recipe, head, step)
        rel = Path("checkpoints")/run.path_for(recipe)/"export"/str(step)/"adapter.safetensors"
        dest = self.root/rel
        if not dest.exists():
            run.export_adapter(self.root, recipe, step)
        require(fingerprint(load_file(dest, device="cpu")) == data["fingerprint"], "exported weights")
        return dict(path=str(rel), file_sha256=checksum(dest), precision=recipe.precision,
                    adapter_sha256=data["fingerprint"], step=step,
                    policy_sha256=head["events"][step-1]["policy_after"],
                    elapsed_s=head["events"][step-1]["elapsed_s"])

    def export_adapter(self, arm, seed=17, *, step=None, at_tau=False):
        """A null tau result explicitly means that no complete update fit the cap."""
        with self._writer():
            recipe = self.recipe(arm, seed)
            head = checked_head(self.root, recipe)
            if at_tau:
                require(recipe.tau is not None and step is None and head["step"] == recipe.steps,
                        "tau requires terminal main arm")
                step = head["tau_step"]
            elif step is None:
                step = recipe.steps
            return self._adapter(recipe, head, step)

    def _matrix(self, recipes, heads):
        """Never truncate prior seeds, redeliver updates, or mix a different locked run."""
        path = self.root/"train"/"steps.jsonl"
        with (path.parent/".steps.lock").open("a") as writer:
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rows = [canonical(_matrix_fields(e))+"\n" for recipe in recipes
                    for e in heads[recipe]["events"]]
            raw = "".join(rows).encode()
            if path.exists():
                previous = path.read_bytes()
                require(previous.endswith(b"\n") and raw.startswith(previous), "matrix rewind or drift")
                if raw == previous:
                    return len(rows), checksum(path)
            run.export_steps(self.root, recipes)
            require(path.read_bytes() == raw, "matrix export mismatch")
            return len(rows), checksum(path)

    def export_node(self, node):
        """Export complete endpoints of one locked node, including both members of each pair."""
        with self._writer():
            self._binding()
            heads, matrix, outputs = {}, [], []
            sequences, ids = set(), set()
            for arm, seed, end in self.plan.targets(node):
                recipe = self.recipe(arm, seed)
                head = checked_head(self.root, recipe)
                require(head["step"] >= end, "node incomplete")
                heads[recipe] = head
                if arm in MAIN and not self.plan.local_only:
                    matrix.append(recipe)
                for event in head["events"][:end]:
                    nums = [event["selection_seq"]]
                    for block in event["blocks"]:
                        if block.get("send_seq") is not None:
                            nums.append(block["send_seq"])
                            require(block["event_id"] not in ids, "teacher event reused")
                            ids.add(block["event_id"])
                    require(not sequences.intersection(nums) and len(nums) == len(set(nums)),
                            "ledger sequence collision")
                    sequences.update(nums)
                item = dict(arm=arm, seed=seed, terminal=self._adapter(recipe, head, end))
                if recipe.tau:
                    step = head["tau_step"]
                    item["tau"] = item["terminal"] if step == end else self._adapter(recipe, head, step)
                    item["tau_seconds"] = recipe.tau
                if seed == 17 and arm in ("W2+", "W4-K"):
                    matches = set()
                    if self.plan.b16:
                        matches.add(8)
                    for n in (self.plan.o_steps, self.plan.p_steps):
                        if n:
                            matches.add(8)
                            if node == "2B.2":
                                matches.add(n)
                    item["matched"] = [item["terminal"] if j == end else self._adapter(recipe, head, j)
                                       for j in sorted(matches)]
                if arm in O+P and end == 32:
                    item["initial_pair"] = self._adapter(recipe, head, 8)
                outputs.append(item)
            lines, journal_sha = self._matrix(matrix, heads) if matrix else (0, None)
            index = self.work/f"{node}.json"
            once(index, dict(node=node, lock_sha256=self.lock, s0_sha256=self.s0["s0_sha256"],
                             plan_sha256=self.plan.sha256, endpoints=outputs, matrix_rows=lines,
                             matrix_sha256=journal_sha, sent_blocks=len(ids)))
            return dict(node=node, manifest=str(index.relative_to(self.root)), sha256=checksum(index),
                        matrix_rows=lines, matrix_sha256=journal_sha, endpoints=len(outputs),
                        missing_tau=sum("tau" in x and x["tau"] is None for x in outputs))
