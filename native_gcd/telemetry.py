"""Numeric cgroup samples only, relative to the start of each Harbor run."""

import datetime
import gzip
import json
from collections import defaultdict


def timestamp(value):
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def collect(trial, env, kind, index):
    doc = json.loads((trial / "result.json").read_bytes())
    zero = timestamp(doc["started_at"])
    windows = {
        stage: [timestamp(doc[stage][key]) for key in ("started_at", "finished_at")]
        for stage in ("environment_setup", "agent_execution", "verifier")
    }
    for line in trial.with_suffix(".samples").read_text().splitlines():
        when, stats = json.loads(line)
        matches = [stage for stage, (a, b) in windows.items() if a <= when <= b]
        assert len(matches) <= 1
        assert set(stats) == {"cpu_s", "memory_B", "rbytes", "wbytes"}
        assert all(v is None or isinstance(v, (float, int)) for v in stats.values())
        yield [env, kind, index, when - zero, matches[0] if matches else None, stats]


def save(path, rows):
    payload = "".join(
        json.dumps(row, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n"
        for row in rows
    )
    path.write_bytes(gzip.compress(payload.encode(), mtime=0))


def check(path, data):
    from controls import delta

    sets = defaultdict(list)
    with gzip.open(path, "rt") as f:
        for line in f:
            env, kind, index, elapsed, stage, stats = json.loads(line)
            assert env in data and kind in ("noop", "oracle") and index in [1, 2, 3]
            assert stage in ("environment_setup", "agent_execution", "verifier", None)
            sets[env, kind, index, "trial"].append((elapsed, stats))
            if stage:
                sets[env, kind, index, stage].append((elapsed, stats))
    keys = {"cpu_s", "peak_memory_B", "rbytes", "wbytes", "sample_count", "span_s"}
    n = 0
    for env, rows in data.items():
        for (kind, stage, index), row in rows.items():
            if kind not in ("oracle", "noop"):
                continue
            records = sets[env, kind, index, stage]
            if stage == "trial":
                assert len(records) > 1
                n += len(records)
            assert delta(records) == {k: v for k, v in row.items() if k in keys}, (
                env,
                kind,
                index,
                stage,
            )
    return n
