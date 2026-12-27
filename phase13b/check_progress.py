"""Recalculate public Phase 1.3B records offline. No client, network or engine required."""

import copy
import json
import math
import sys
from pathlib import Path

from evidence import parse, require

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "phase1_4models"))
import gcd_guard


def read(name):
    return json.loads((HERE / "measurements" / (name + ".json")).read_text())


def check_native(engine, fixture):
    require(engine["specs"] == gcd_guard.INPUTS and engine["mock_only"], "input identity")
    require(
        engine["lease"] == {"other_state_exit": 73, "second_started": False}, "exclusive engine"
    )
    release = engine["shutdown"]
    require(
        release["engine_exit"] == 0
        and all(release[k] for k in ("cgroups_restored", "own_temp_removed", "no_containers")),
        "cleanup",
    )
    layers = engine["layers"]
    require(
        set(layers) == {"normal", "truncated", "noop", "built"}
        and all(row == layers["built"] for row in layers.values()),
        "image layers",
    )
    cold, warm = engine["builds"]
    require(
        cold["cache_hits"] == 0
        and warm["cache_hits"] > 0
        and all(r["wall_s"] > 0 for r in (cold, warm)),
        "build records",
    )
    require(
        fixture["real_model_requests"] == 0 and fixture["distinct_containers"] == 3,
        "mock isolation",
    )
    require(
        sum(fixture["loopback_counts"].values()) == fixture["local_posts"] == 5, "loopback requests"
    )
    rows = fixture["receipts"]
    require(
        len(rows) == len({r["profile"] for r in rows}) == 3
        and {r["kind"] for r in rows} == {"normal", "truncated", "noop"},
        "trial identity",
    )
    for x in rows:
        k = x["kind"]
        require(
            x["environment"] == "native" and x["run"] == 1 and fixture["timing"][k]["verifier"] > 0,
            "native trial",
        )
        require(
            not x["qualified"]
            and not x["task_passed"]
            and x["quality"] == x["otq"] == x["checkpoints"] == 0,
            "negative control",
        )
        if k != "noop":
            require(
                x["mock_http"] == fixture["loopback_counts"][k] == 2
                and (x["tool_rc"], x["finish"])
                == {"normal": (0, "end_turn"), "truncated": (23, "max_tokens")}[k],
                "tool or client exit",
            )


def check_recovery(records, sta, run):
    require(
        [x["number"] for x in records] == [134, 165, 173, 178, 182, 210, 214, 218],
        "recovery coverage",
    )
    for x in records:
        require(x["files_unchanged"] and x["checked_members"] > 0, "file verification")
        require(
            x["security"]
            == dict(
                cpus=16,
                network="none",
                ipc="private",
                pids=4096,
                memory_B=24 * 2**30,
                write_pool_B=30 * 2**30,
                has_host_binds=False,
                privileged=False,
            ),
            "isolation",
        )
        require(
            math.isclose(
                x["total_s"],
                sum(
                    x[k]
                    for k in ("host_prepare_s", "container_s", "restore_s", "tools_s", "cleanup_s")
                ),
                abs_tol=1e-4,
            ),
            "recovery time",
        )
        main = {r["path"]: r for r in x["main"]}
        require(
            len(main) == len(x["main"]) and main and all(p.startswith("app/out/") for p in main),
            "main outputs",
        )
        for p, v in main.items():
            require(v["top"] == "gcd", "design")
            if p.endswith(".odb"):
                for key, stage in (("tcl", "tcl_odb"), ("python", "python_odb")):
                    parse(
                        stage,
                        v["observations"][key],
                        dict(v, actual_path=p, read_sha256=v["sha256"]),
                    )
    require(
        records[-1]["number"] == sta["number"] == run["usage"]["verified_boundaries"], "final point"
    )
    for suffix in ("odb", "gds", "spef", "def"):
        name = "6_final." + suffix
        require(sta[suffix + "_sha256"] == run["archive"][name], "delivery digest")
        if suffix in ("odb", "gds"):
            require(main["app/out/" + name]["sha256"] == run["archive"][name], "readback digest")
    require(
        main["app/out/6_final.odb"]["instances"] == sta["instances"] and sta["spef_nets"] > 0,
        "extraction",
    )
    parse("sta", sta["observations"], {})
    require(
        sta["slack_ns"] == {s.split()[2]: float(s.split()[3]) for s in sta["observations"]},
        "STA values",
    )
    require(abs(sta["slack_ns"]["max"] - run["final"]["metrics"]["wns_ns"]) < 1e-5, "setup slack")
    geo = run["geometry"]
    require(
        geo["all_polygons_equal"]
        and geo["layers"] > 0
        and geo["layers_with_differences"] == 0
        and geo["text_and_anchor_equal"],
        "geometry",
    )
    require(
        geo["structure"]["delivered"]["ignoring_dates_and_properties"]
        == geo["structure"]["endorsed"]["ignoring_dates_and_properties"],
        "GDS records",
    )
    require(
        all(v["matched"] == v["total"] > 0 for v in run["file_matches"].values()),
        "archive coverage",
    )


def check_scoring(run):
    require(
        not run["official"]
        and run["training_use"] == "evaluation_only"
        and run["environment"] == "qemu-tcg",
        "scope",
    )
    require(
        run["terminal"] == "end_turn"
        and not run["unresolved_send"]
        and run["usage"]["active_pending"] == 0
        and run["retries"] == 0,
        "terminal state",
    )
    u = run["usage"]
    posts, tools, elapsed = u["previous"]
    prior = run["prior_segments"]
    require(
        posts == sum(s["gateway_posts"] for s in prior)
        and tools == sum(s["tool_events"] for s in prior)
        and elapsed == round(sum(s["agent_seconds"] for s in prior), 3),
        "prior segments",
    )
    require(
        posts + u["verified_segment_receipts"] == u["posts"]
        and tools + u["verified_boundaries"] == u["tools"],
        "counts",
    )
    require(
        round(elapsed + run["timing"]["agent_s"], 3) == run["cumulative_solve_s"]
        and math.isclose(run["cumulative_solve_s"] + run["remaining_protocol_s"], 57600),
        "budget",
    )

    def quality(x):
        require(
            x["verified"]
            and all(x[k]["passed"] == x[k]["required"] > 0 for k in ("functional", "physical")),
            "checks",
        )
        g = math.prod(ref / x["metrics"][key] for key, ref in run["normalization"].items())
        require(math.isclose(g, x["g"], abs_tol=1e-12, rel_tol=1e-12), "quality")
        return g

    final = run["final"]
    require(
        final["qualified"] == run["final_qualified"]
        and math.isclose(quality(final), run["final_quality_score"], rel_tol=1e-12),
        "final score",
    )
    points = run["history"]
    require(
        0 < len(points) == run["checkpoints"] == len({p["iter"] for p in points}) <= 12,
        "checkpoint count",
    )
    horizon = final["work_cpu_ns"]
    require(math.isclose(horizon / 1e9, run["horizon_cpu_s"]), "agent CPU")
    area = best = prev = qualified = 0
    for p in points:
        t = p["work_cpu_ns"]
        require(p["admitted"] and prev <= t <= horizon, "checkpoint order")
        area += (t - prev) * best
        if p["qualified"]:
            best = max(best, quality(p))
            qualified += 1
        prev = t
    require(
        qualified == run["qualified_checkpoints"]
        and points[-1]["input_odb"] == run["archive"]["6_final.odb"],
        "checkpoint identity",
    )
    raw = (area + (horizon - prev) * best) / horizon * qualified / len(points)
    require(round(raw, 4) == run["OTQ"] and run["threshold"] == 1.01, "OTQ")
    require(
        run["task_passed"]
        == (
            run["grading_status"] == "complete"
            and final["qualified"]
            and run["OTQ"] >= run["threshold"]
        ),
        "task status",
    )
    return raw


def main():
    data = [read(name) for name in ("native", "fixtures", "recovery", "sta", "exploration")]

    def verify(engine, fixtures, points, sta, run):
        check_native(engine, fixtures)
        check_recovery(points, sta, run)
        return check_scoring(run)

    raw = verify(*data)
    for i in range(6):
        x = copy.deepcopy(data)
        if i == 0:
            x[1]["real_model_requests"] = 1
        if i == 1:
            x[2][-1]["main"][0]["path"] = "tmp/testout/4_route.odb"
        if i == 2:
            x[3]["observations"] = []
        if i == 3:
            x[4]["history"][0]["g"] += 0.1
        if i == 4:
            x[4]["history"][-1]["input_odb"] = "0" * 64
        if i == 5:
            x[4]["task_passed"] = True
        try:
            verify(*x)
        except ValueError:
            continue
        raise ValueError(f"negative case {i} accepted")
    print("PASS 3 native controls, 8 recoveries, 2 checkpoints, 6 negative cases")
    print(
        "Qualified =",
        data[-1]["final_qualified"],
        "quality =",
        data[-1]["final_quality_score"],
        "OTQ =",
        raw,
        "task_passed =",
        data[-1]["task_passed"],
    )


if __name__ == "__main__":
    main()
