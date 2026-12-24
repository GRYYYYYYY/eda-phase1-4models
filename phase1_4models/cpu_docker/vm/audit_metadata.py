"""Independently compare VM, host and calibration records. No external IO."""

import json
from pathlib import Path
import sys
from cpu_docker.vm.audit_vm import console


def compare(host, guest):
    assert host[-1] == dict(metadata_attempts=2, inference_permitted=False)
    assert [x["index"] for x in host[:-1]] == list(range(5))
    assert [x["operation"] for x in guest] == [
        "CATALOG",
        "POST",
        "OTHER_HOST",
        "CATALOG",
        "CATALOG",
        "NOAUTH",
    ]
    assert [x["channel"] for x in guest] == ["chatgpt"] + ["ssy"] * 5
    assert [x["path"] for x in host[:-1]] == [
        None,
        None,
        "/api/v1/models",
        "/api/v1/models",
        "/api/v1/balance",
    ]
    replies = [x["reply"] for x in guest]
    assert [x["response"] for x in host[:-1]] == replies[1:]
    assert [r.get("denied") for r in replies] == [
        "channel",
        "policy",
        "policy",
        None,
        "duplicate",
        None,
    ]
    catalog, negative = replies[3], replies[5]
    assert catalog["status"] == 200 and negative["status"] == 401
    assert all(r["tls"] in ("TLSv1.2", "TLSv1.3") for r in (catalog, negative))
    assert set(catalog["ids"]) == {
        "anthropic/claude-opus-5.5",
        "anthropic/claude-fable-5.2",
    }
    assert len(bytes.fromhex(catalog["digest"])) == 32
    return dict(
        anonymous_catalog=catalog["ids"],
        balance_no_auth=negative["status"],
        denied=4,
        metadata_gets=2,
        model_calls=0,
        permission="unknown",
    )


def audit(path, target):
    ident, log = console(path)
    assert ident == target and "METADATA_ONLY_PASS" in log and "GCD_RECHECK True" in log
    net = json.loads((path / "raw/network.json").read_text())
    assert net["target"] == ident and net["connections_permitted"] is False
    assert net["cli"]["ssy"]["netns"] != net["cli"]["chatgpt"]["netns"]
    boot = (path.parent / (path.name + ".console")).read_text()
    assert "metadata host exit 0" in boot and "EXPORTED" in boot and "-nic none" in boot
    host = [
        json.loads(x) for x in (path / "metadata-host.jsonl").read_text().splitlines()
    ]
    guest = json.loads((path / "raw/metadata.json").read_text())
    return dict(target=ident, mode="METADATA_ONLY", **compare(host, guest))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    print(
        json.dumps(
            audit(
                Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())["target"]
            ),
            indent=2,
        )
    )
