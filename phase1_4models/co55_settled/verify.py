"""Read-only verification of the local native-client fixture and the staged policy."""
import json
from pathlib import Path

from .replay import replay
from .review_budget import verify, charges


def read(path):
    return json.loads(path.read_bytes())


def check(here):
    pkg = Path(__file__).resolve().parent
    for name, filename in (("budget.py", "budget_v2.py"), ("review_budget.py", "review_budget.py")):
        assert (pkg/name).read_bytes() == (here/filename).read_bytes()
    scope = read(here/"scope.json")
    assert scope["policy"] == "settled_usage_only" and scope["reserve_micro"] == 0
    assert scope["concurrency"] == 1 and scope["paid_retries"] is False
    assert not any((here/"attempts").iterdir())
    assert not (here/"B").exists()
    dry = here/"dry1"
    proof = read(here/"checked.json")
    assert proof["fixture"] and proof["provider_posts"] == 0
    session = read(dry/"binding.json")
    boot = session["start"]
    assert session["mode"] == "test" and session["limits"]["meter"] == scope["policy"]
    assert not boot["official"] and boot["route"] == "CO55"
    result = dry/"raw/attempts"/boot["attempt"]
    restored = read(result/"restored.json")
    assert restored["restored"] == read(here/"overlay/source.json")["members"]
    assert len(restored["restored"]) == 11 and restored["workpoint"] == scope["workpoint"]
    total = 0
    for i, stop in enumerate(("tool_use", "max_tokens"), 1):
        r = read(dry/f"result-{i}.json")
        assert r["stop_reason"] == stop
        assert r["max_output"] == r["requested_output"] == 32768
        assert verify(r, total, total, 0) == (0, 0)
        total += charges(r)[0]
    assert read(dry/"closed.json")["requests"] == 2
    meter = read(dry/"fixture-ledger.json")
    assert meter["slot_usage_micro"] == meter["usage_guard_micro"] == total
    assert meter["pending_requests"] == meter["slot_inflight_micro"] == meter["inflight_micro"] == 0
    assert read(here/"replay.json") == replay(here.parent)
    return dict(policy=scope["policy"], simulation_only=True, model_posts=0, cost_cny=0,
                restored_files=len(restored["restored"]), local_messages=2,
                reserve_micro=0, pending_requests=0, output_reductions=0, automatic_retries=0)


if __name__ == "__main__":
    assert __debug__
    print(json.dumps(check(Path(__file__).resolve().parents[1]/"evidence/p12/gcd-B-settled"), indent=2))
