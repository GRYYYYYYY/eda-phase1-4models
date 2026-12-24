"""Recompute guest loopback evidence. Never installs receipts or starts a client."""

import hashlib
import json
from pathlib import Path
import sys

import core
from adapters import IDS, sha
from cpu_docker.vm.audit_vm import console


def audit(path, target):
    assert __debug__
    observed, log = console(path)
    assert target == observed and "GCD_RECHECK True" in log
    assert "LOCAL_FIXTURE_COMPLETE" in log
    assert core.load(path / "raw/network.json")["connections_permitted"] is False
    networks = {}
    unique = set()
    cases = []
    command = "sha256sum /app/challenge | cut -c1-64 | tee /app/answer"
    for key in ("CO55", "XS61", "CF52", "XA63"):
        folder = path / "raw/local-fixture" / key
        assert f"LOCAL_RESULT {key} True 2" in log
        assert not (folder / "receipt.json").exists()
        limits = core.load(folder / "limits.json")
        assert limits["mode"] == "LOCAL_FIXTURE" and limits["target"] == target
        ns = limits["network"]
        claude = key.startswith("C")
        assert networks.setdefault(claude, ns) == ns
        result = core.load(folder / "fixture.json")
        assert result["mode"] == "LOCAL_FIXTURE" and result["route"] == key
        reqs = result["requests"]
        assert len(reqs) == 2 and [r["tool_return"] for r in reqs] == [False, True]
        assert all(
            r["model"] == IDS[key]
            and r["effort"] == "high"
            and r["exact_prompt"] is True
            and r["path"] == ("/v1/messages" if claude else "/v1/responses")
            for r in reqs
        )
        events = [
            json.loads(s) for s in (folder / "public.jsonl").read_text().splitlines()
        ]
        assert all(e["training_use"] == "evaluation_only" for e in events)
        tools = [e for e in events if e["type"] == "tool"]
        finals = [e for e in events if e["type"] == "final"]
        assert len(tools) == len(finals) == 1 and finals[0] == events[-1]
        tool, final = tools[0], finals[0]
        assert tool["exit"] == 0 and tool["command_sha256"] == sha(command.encode())
        assert final["confirmed"] is True and not final["truncated"]
        assert final["source"] == ("claude" if claude else "codex")
        check = core.load(folder / "probe_check.json")
        digest = check["input_sha256"]
        assert len(bytes.fromhex(digest)) == 32 and digest not in unique
        unique.add(digest)
        assert (
            check["file_sha256"] == hashlib.sha256((digest + "\n").encode()).hexdigest()
        )
        body = dict(exit=0, stdout=digest + "\n", stderr="")
        assert tool["result_sha256"] == sha(json.dumps(body).encode())
        assert (
            final["text"] == "fixture " + digest
            and check["match"] is True
            and result["passed"] is True
        )
        cases.append(
            dict(
                route=key,
                client=final["source"],
                mock_requests=len(reqs),
                tool_return=True,
                confirmed=True,
            )
        )
    assert len(set(networks.values())) == 2
    return dict(mode="LOCAL_FIXTURE", target=target, cases=cases, provider_requests=0)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    print(
        json.dumps(audit(Path(sys.argv[1]), core.load(sys.argv[2])["target"]), indent=2)
    )
