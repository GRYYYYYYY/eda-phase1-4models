"""Semantic gates for experiment series; no reference-specific output constants."""

import math
import re


def require(ok, label):
    if not ok:
        raise ValueError(label)


def one_to_one(events, receipts, expected):
    index = {}

    def key(item):
        result = tuple(item[k] for k in ("environment", "kind", "run"))
        require(
            type(result[-1]) is int and result[-1] > 0 and result in expected, "unknown trial key"
        )
        return result

    for trial in events:
        k = key(trial)
        require(k not in index and trial["stage"] == "trial", "duplicate or invalid trial")
        index[k] = trial
    require(set(index) == expected, "incomplete trial coverage")
    seen = set()
    profiles = set()
    for rec in receipts:
        k = key(rec)
        require(k not in seen, "duplicate receipt")
        seen.add(k)
        require(rec.get("profile") not in profiles, "relabelled trial")
        profiles.add(rec.get("profile"))
        for field in ("point", "dispatch", "profile", "rubric"):
            if field in index[k]:
                require(field in rec, "missing binding")
        for name in (
            "quality",
            "otq",
            "qualified",
            "task_passed",
            "checkpoints",
            "reward",
            "profile",
            "rubric",
            "point",
            "dispatch",
        ):
            if name in index[k] and name in rec:
                require(
                    type(index[k][name]) == type(rec[name]) and index[k][name] == rec[name],
                    f"{name} mismatch",
                )
        for name in ("quality", "otq"):
            require(
                type(rec.get(name)) in (int, float)
                and math.isfinite(rec[name])
                and index[k][name] == rec[name],
                "score",
            )
        for name in ("profile", "rubric"):
            require(bool(re.fullmatch("[0-9a-f]{64}", rec[name])), "digest")
    require(seen == expected, "incomplete receipt coverage")


def parse(stage, obs, version):
    require(
        type(obs) == list and obs and all(type(x) == str and x.strip() for x in obs),
        "missing observation " + stage,
    )

    def whole(expression):
        require(len(obs) == 1, "arity")
        match = re.fullmatch(expression, obs[0])
        require(match is not None, "format " + stage)
        return match.groups()

    if stage == "rtl":
        n, aborted, latency = map(
            int, whole(r"PASS transactions=(\d+) reset_aborts=(\d+) max_latency=(\d+)")
        )
        require(n > 0 and n == version["transactions"], "rtl workload")
    elif stage in ("sta", "continue_b"):
        seen = set()
        for line in obs:
            m = re.fullmatch(
                r"worst slack (max|min) ([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)", line
            )
            require(m is not None and math.isfinite(float(m[2])) and m[1] not in seen, "slack")
            seen.add(m[1])
        require(seen == ({"max", "min"} if stage == "sta" else {"max"}), "timing coverage")
    elif stage == "gds":
        cells, size = map(int, whole(r"GDS_OK (\d+) (\d+)"))
        require(
            cells > 0 and size > 0 and (cells, size) == (version["cells"], version["bytes"]),
            "layout identity",
        )
    else:
        require(
            stage
            in ("tcl_odb", "python_odb", "odb_builtin_b", "read_b", "reload_b", "read_routed_b"),
            "unrecognized reader",
        )
        tool = "PY" if stage in ("python_odb", "odb_builtin_b") else "TCL"
        name, num = whole(tool + r"_ODB_OK (\S+) (\d+)")
        require(
            int(num) > 0 and (name, int(num)) == (version["top"], version["instances"]),
            "wrong database",
        )
        require(
            version["actual_path"] == version["path"]
            and version["sha256"] == version["read_sha256"]
            and bool(re.fullmatch("[a-f0-9]{64}", version["sha256"])),
            "wrong database binding",
        )


def verify_series(data, receipts, versions, runs):
    expected = {(e, k, i) for e in data for k in ("oracle", "noop") for i in runs}
    events = []
    stages = {
        "flow": ["rtl", "sta", "gds", "tcl_odb", "python_odb"],
        "recovery": ["read_b", "odb_builtin_b", "continue_b", "reload_b", "read_routed_b"],
    }
    for env, rows in data.items():
        for k, keys in stages.items():
            for i in runs:
                for stage in keys:
                    rec = rows[k, stage, i]
                    require(
                        (rec["kind"], rec["stage"], rec["run"]) == (k, stage, i),
                        "misindexed observation",
                    )
                    parse(stage, rec.get("observations"), versions[env, k, stage, i])
        for (k, s, i), r in rows.items():
            if s == "trial":
                events.append(dict(r, environment=env))
    one_to_one(events, receipts, expected)
