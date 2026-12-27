"""Offline receipt and timing review, no Docker or inference access."""

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

from evidence import one_to_one


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def load(f):
    return json.loads(f.read_bytes())


def lines(f):
    return list(map(json.loads, f.read_text().splitlines()))


def utc(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()


def duration(d):
    return utc(d["finished_at"]) - utc(d["started_at"])


def traffic(attempts, cases):
    counts = {}
    forwarded = 0
    for p in attempts.iterdir():
        if not p.is_dir():
            continue
        name = cases.get(p.name, "aborted-" + str(len(counts)))
        limits, listener = load(p / "limits.json"), load(p / "listener")
        assert not limits["allow_retry"] and limits["fixture"]
        assert limits["netns"] == "/proc/%d/ns/net" % listener["pid"]
        assert listener["interfaces"] == ["lo"] and listener["address"] == "127.0.0.1"
        events = p / "events"
        assert not (p / "blocked").exists()
        pairs = sorted(f for f in events.iterdir() if f.name.isdigit())
        assert len(pairs) == len(list(events.glob("*.receipt"))) and len(pairs) in (1, 2)
        for i, f in enumerate(pairs, 1):
            post, receipt = load(f), load(f.with_suffix(".receipt"))
            assert post.items() <= receipt.items() and receipt["seq"] == i
            forwarded += int(listener["upstream"] is not None or receipt["route"] != "loopback")
        counts[name] = len(pairs)
    assert forwarded == 0 and set(cases.values()) <= counts.keys()
    return dict(
        real_model_requests=forwarded, local_posts=sum(counts.values()), loopback_counts=counts
    )


def audit(t):
    state = t / "engine"
    attempts = t / "bundle/phase1_4models/raw/attempts"
    rows = []
    receipts = []
    bindings = set()
    contexts = []
    sources = [("noop", next((state / "empty").glob("gcd-noop-*/result.json")).parent, None)]
    for case in ("normal", "truncated"):
        p = attempts / (state / (case + ".attempt")).read_text().strip()
        sources.append((case, p / "trial", p))
    timing = {}
    for case, trial, p in sources:
        meta = load(trial / "result.json")
        gate = load(trial / "execution_policy.json")
        isolation = load(trial / "isolation.json")
        clock = load(trial / "agent_clock_end.json")["clock"]
        grade = load(trial / "verifier/rubric_result.json")
        reward = float((trial / "verifier/reward.txt").read_text())
        assert (
            meta["trial_name"] == trial.name
            and meta["task_name"] == "ic-atlas-spec2gds-digital/gcd"
        )
        assert grade["task_id"] == "ic-atlas/gcd-sky130hd"
        assert meta["verifier_result"]["rewards"]["reward"] == reward == grade["reward_score"]
        assert grade["grading_status"] == "complete" and grade["score_available"]
        assert grade["otq_available"] and grade["final_quality_available"]
        assert load(trial / "agent_clock_end.json")["state"] == "sealed-before-test-upload"
        assert gate["reference_check"] == (None if p else "noop")
        assert p or gate["no_model_calls"]
        assert gate["solution_injection_authorized"] is False and gate["mode"] == (
            "solving-rollout" if p else "reference-validation"
        )
        assert (
            clock["state"] == "complete"
            and clock["reason"] == "finished"
            and not meta["exception_info"]
        )
        assert (
            isolation["allocated_cpus"],
            isolation["memory_bytes"],
            isolation["pids_limit"],
            isolation["network_mode"],
        ) == (16, 24 * 2**30, 4096, "none")
        assert isolation["container_id"] not in bindings
        bindings.add(isolation["container_id"])
        contexts.append(
            dict(
                context=isolation["context_sha256"],
                **{
                    n: sha(trial / n)
                    for n in (
                        "official_tests_manifest.json",
                        "source_tests_manifest.json",
                        "task_config.toml",
                        "runtime_config.json",
                    )
                },
            )
        )
        key = dict(environment="native", kind=case, run=1)
        fields = dict(
            quality=grade["final_quality_score"],
            qualified=grade["final_qualified"],
            task_passed=grade["task_passed"],
            otq=grade["otq_score"],
            checkpoints=grade["verified_history_count"],
            reward=reward,
        )
        assert (
            not fields["qualified"]
            and fields["quality"] == reward == fields["otq"] == 0
            and fields["checkpoints"] == 0
            and not fields["task_passed"]
        )
        duration_map = {
            k: duration(meta[k]) for k in ["environment_setup", "agent_execution", "verifier"]
        }
        duration_map.update(harbor_result=duration(meta), seal_reason=clock["reason"])
        evidence = dict(
            profile=sha(trial / "result.json"),
            rubric=sha(trial / "verifier/rubric_result.json"),
            seal=sha(trial / "agent_clock_end.json"),
        )
        if p:
            assert not (p / "blocked").exists()
            listener = load(p / "listener")
            assert (
                listener["interfaces"] == ["lo"]
                and listener["address"] == "127.0.0.1"
                and listener["upstream"] is None
            )
            assert len(list((p / "events").glob("*.receipt"))) == 2
            pairs = []
            for n in [1, 2]:
                event = load(p / "events" / str(n))
                rec = load(p / "events" / f"{n}.receipt")
                assert (
                    event.items() <= rec.items() and rec["seq"] == n and rec["route"] == "loopback"
                )
                assert (
                    rec["model"] == "anthropic/claude-opus-5.5"
                    and rec["effort"] == "high"
                    and rec["exact_prompt"]
                )
                pairs.append(rec)
            assert (
                pairs[0]["stop"] == "tool_use"
                and pairs[1]["tool_return"]
                and pairs[1]["stop"] == ("max_tokens" if case == "truncated" else "end_turn")
            )
            trace = lines(p / "private-tools.jsonl")
            assert [x["event"] for x in trace] == ["start", "result"] and trace[-1]["exit"] == (
                23 if case == "truncated" else 0
            )
            point = load(p / "boundary.json")
            note = load(p / "recovery/latest.json")
            assert (
                point["point"] == note["point"] == sha(p / "recovery" / (point["point"] + ".point"))
            )
            assert (
                note["identity"]["attempt"] == p.name
                and note["identity"]["image"] == isolation["actual_image_id"]
            )
            assert (
                point["rootfs"] == load(state / "build1.json")["rootfs"]
                and point["write_pool_B"] == 30 * 2**30
            )
            assert note["progress"]["tools_sha256"] == sha(p / "private-tools.jsonl")
            tags = [x["type"] for x in lines(p / "public.jsonl")]
            if case == "truncated":
                assert "output_limited" in tags and "final" not in tags
            else:
                assert "final" in tags
            stamp = load(p / "times.json")
            assert (
                pairs[0]["sent_at"]
                <= trace[0]["timestamp"]
                <= trace[1]["timestamp"]
                <= stamp["ack"]
                <= pairs[1]["sent_at"]
            )
            duration_map.update(
                host_prepare=stamp["runner_start"] - stamp["start"],
                runner=stamp["runner_end"] - stamp["runner_start"],
                tool=trace[1]["timestamp"] - trace[0]["timestamp"],
                snapshot_to_ack=stamp["ack"] - trace[1]["timestamp"],
                mock_service=sum(x["finished_at"] - x["sent_at"] for x in pairs),
                model_wait=None,
                restore=stamp["restore_readback"] - stamp["restore_start"],
                restore_cleanup=stamp["end"] - stamp["restore_readback"],
                post_verify_runner=stamp["runner_end"] - utc(meta["verifier"]["finished_at"]),
                wall=stamp["end"] - stamp["start"],
            )
            evidence.update(
                point=point["point"],
                dispatch=sha(p / "events/2.receipt"),
                mock_http=len(pairs),
                tool_rc=trace[-1]["exit"],
                finish=pairs[-1]["stop"],
            )
        else:
            event = next(x for x in lines(state / "empty/timing.jsonl") if x["stage"] == "trial")
            duration_map["runner"] = event["wall_s"]
            assert (
                event["quality"] == fields["quality"]
                and event["otq"] == fields["otq"]
                and event["layer_B"] == 30 * 2**30
            )
        timing[case] = duration_map
        rows.append(
            dict(
                key,
                stage="trial",
                quality=fields["quality"],
                otq=fields["otq"],
                reward=meta["verifier_result"]["rewards"]["reward"],
                profile=sha(trial / "result.json"),
                rubric=sha(trial / "verifier/rubric_result.json"),
            )
        )
        receipts.append(dict(key, **fields, **evidence))
    assert all(c == contexts[0] for c in contexts)
    one_to_one(rows, receipts, {("native", k, 1) for k, _, _ in sources})
    return dict(
        timing=timing,
        receipts=receipts,
        identity=contexts[0],
        **traffic(attempts, {p.name: k for k, _, p in sources if p}),
        distinct_containers=len(bindings),
        scope="isolated_mock_and_noop",
        accounting="evaluation_only",
    )


if __name__ == "__main__":
    data = audit(Path(sys.argv[1]))
    print(json.dumps(data, indent=2, sort_keys=True))
