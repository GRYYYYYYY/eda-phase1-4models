"""Read headers only. Never import model code or load weights."""

from pathlib import Path
import re
import json, os, hashlib, struct

P = Path(os.environ.get("QWEN_MODEL_DIR", "models/Qwen4-35B-A3B"))


def inspect():
    idx = P / "model.safetensors.index.json"
    out = {
        "path": str(P),
        "status": "PENDING",
        "gpu": bool(list(Path("/dev").glob("nvidia[0-9]*"))),
        "endpoint_configured": any(
            os.getenv(k)
            for k in (
                "VLLM_BASE_URL",
                "QWEN_BASE_URL",
                "QWEN4_ENDPOINT",
                "QWEN_API_BASE",
                "SGLANG_BASE_URL",
            )
        ),
        "shards": [],
    }
    if not idx.exists():
        return out
    index = json.loads(idx.read_bytes())["weight_map"]
    out.update(
        index_sha256=hashlib.sha256(idx.read_bytes()).hexdigest(),
        architecture=json.loads((P / "config.json").read_bytes())["architectures"],
    )
    for part in sorted(set(index.values())):
        x = P / part
        with x.open("rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            assert 0 < n < 100000000
            header = f.read(n)
            t = json.loads(header)
            t.pop("__metadata__", None)
        assert set(t) == {k for k, v in index.items() if v == part}
        assert max(v["data_offsets"][1] for v in t.values()) + 8 + n == x.stat().st_size
        out["shards"].append(
            dict(
                name=part,
                size=x.stat().st_size,
                header_sha256=hashlib.sha256(header).hexdigest(),
            )
        )
    out.update(
        count=len(out["shards"]),
        tensors=len(index),
        bytes=sum(i["size"] for i in out["shards"]),
    )
    return out


def open_candidate(row):
    """Return only authorized open indices. No conversion from commercial evaluation logs."""
    if (
        row.get("source") != "Qwen4-35B-A3B"
        or row.get("training_use") != "open_approved"
        or row.get("design") not in ("gcd", "axis-arb-mux", "dds", "i2c")
        or not row.get("authorization_ref")
    ):
        raise PermissionError("quarantined")
    if (
        row.get("allowed_action") not in ("reverify", "continue", "repair", "rollback")
        or not re.fullmatch("[a-f0-9]{64}", row.get("parent_sha256", ""))
        or type(row.get("remaining_seconds")) != int
        or not 0 <= row["remaining_seconds"] <= 57600
    ):
        raise ValueError("invalid public state")
    return {
        k: row[k]
        for k in (
            "design",
            "source",
            "parent_sha256",
            "public_evidence_ids",
            "remaining_seconds",
            "allowed_action",
            "authorization_ref",
        )
    }


if __name__ == "__main__":
    print(json.dumps(inspect(), indent=2))
