"""Optional in-memory monotonic timing and offline G1 aggregation.

Never wraps the gateway, changes decisions, or persists data. Durations in
seconds. One group represents one source, arm, run, window and clock domain.
"""
from collections import defaultdict
from contextlib import contextmanager
from math import fsum, isfinite
from time import monotonic

STAGES = ("read", "parse", "lock_wait", "prefix", "anchor", "evidence",
          "connect", "persist", "wait", "backup", "other")
# Half-open ranges. Keep the target and the 239/240 transition visible.
CUTS = {
    "body_bytes": (0, 1_000_000, 2_000_000, 3_000_000, 3_214_822, 4_194_305),
    "turns": (0, 1, 32, 120, 220, 238, 239, 240, 259),
    "tools": (0, 1, 41, 42, 130, 230, 248, 249, 250, 269),
}


class Sampler:
    """Make one sampler per request/window. All entries use the same clock."""

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.spans = []

    @contextmanager
    def span(self, stage):
        if stage not in STAGES:
            raise ValueError("stage")
        start = self.clock()
        try:
            yield
        finally:
            self.spans.append(dict(stage=stage, start=start, end=self.clock()))


def _bounds(record):
    start, end = record["start"], record["end"]
    if not all(type(x) in (int, float) and isfinite(x) and x >= 0 for x in (start, end)):
        raise ValueError("clock")
    if start > end:
        raise ValueError("clock_order")
    return start, end


def timeline(rows):
    """Interval union for one monotonic domain, without filling unmeasured gaps."""
    pieces = sorted(_bounds(row) for row in rows)
    if not pieces:
        raise ValueError("empty_timeline")
    start = cursor = pieces[0][0]
    gaps = []
    serial = fsum(b - a for a, b in pieces)
    for a, b in pieces:
        if a > cursor:
            gaps.append(a - cursor)
        cursor = max(cursor, b)
    gap = fsum(gaps)
    union = cursor - start - gap
    return dict(start=start, end=cursor, serial=serial, union=union,
                gap=gap, overlap=max(0., serial - union))


def partition(row):
    """Split a window into disjoint innermost intervals and inclusive call sums.

    Crossing spans or ties between stages are ambiguous. Do not choose an
    owner by order of instrumentation. Rechecks remain separate diagnostics.
    """
    start, end = _bounds(row)
    spans = []
    points = {start, end}
    for span in row["spans"]:
        a, b = _bounds(span)
        stage = span["stage"]
        if stage not in STAGES or not start <= a <= b <= end:
            raise ValueError("span")
        spans.append((a, b, stage))
        points.update((a, b))
    calls = defaultdict(int)
    inclusive = defaultdict(float)
    repeated = defaultdict(float)
    exclusive = defaultdict(float, unassigned=0., overlap=0.)
    for a, b, stage in sorted(spans, key=lambda s: (s[0], -s[1])):
        calls[stage] += 1
        inclusive[stage] += b - a
        exclusive[stage] += 0.
        if calls[stage] > 1:
            repeated[stage] += b - a
    points = sorted(points)
    for a, b in zip(points, points[1:]):
        active = [(l, r, s) for l, r, s in spans if l <= a and b <= r]
        chosen = "unassigned"
        if active:
            left = max(l for l, _, _ in active)
            right = min(r for _, r, _ in active)
            inner = {s for l, r, s in active if l == left and r == right}
            chosen = inner.pop() if len(inner) == 1 else "overlap"
        exclusive[chosen] += b - a
    return dict(elapsed=end - start, calls=dict(calls), inclusive=dict(inclusive),
                repeated=dict(repeated), exclusive=dict(exclusive))


def _stats(pairs):
    # One duration per observed request, never fill an unobserved stage with zero.
    values = sorted(pairs)
    n = len(values)
    return dict(n=n, total=fsum(x for x, _ in values),
                p50=values[(n * 50 - 1) // 100][0], p95=values[(n * 95 - 1) // 100][0],
                slowest=[dict(inbound=i, seconds=x)
                         for x, i in sorted(values, key=lambda p: (-p[0], p[1]))[:5]])


def _summary(items):
    metrics = defaultdict(list)
    calls = defaultdict(int)
    for i, parts in items:
        metrics["elapsed"].append((parts["elapsed"], i))
        for key in ("inclusive", "exclusive", "repeated"):
            for stage, duration in parts[key].items():
                metrics[key + "." + stage].append((duration, i))
        for stage, count in parts["calls"].items():
            calls[stage] += count
    return dict(n=len(items), calls=dict(calls),
                metrics={k: _stats(v) for k, v in sorted(metrics.items())})


def _bucket(axis, value):
    if value is None:
        return "NA"
    if type(value) is not int or value < 0:
        raise ValueError("axis")
    cuts = CUTS[axis]
    for lo, hi in zip(cuts, cuts[1:]):
        if value < hi:
            return f"[{lo},{hi})"
    return f"[{cuts[-1]},inf)"


def summarize(rows):
    """Return JSON-compatible per-group totals and three independent histograms."""
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        source, arm, run = row["source"], row["arm"], row.get("run", 1)
        window = row.get("window", "pre_intent")
        inbound = row["inbound"]
        if (source not in ("private", "natural", "direct", "injected")
                or arm not in ("A", "B", None)
                or window not in ("pre_intent", "post_intent", "tool", "backup",
                                  "wait", "session", "function")
                or any(type(x) is not int or x < 1 for x in (run, inbound))):
            raise ValueError("group")
        key = (source, arm, run, window)
        if (key, inbound) in seen:
            raise ValueError("duplicate_window")
        seen.add((key, inbound))
        groups[key].append(row)
    result = []
    for (source, arm, run, window), group in groups.items():
        items = []
        by_axis = {axis: defaultdict(list) for axis in CUTS}
        for row in group:
            item = row["inbound"], partition(row)
            items.append(item)
            for axis in CUTS:
                by_axis[axis][_bucket(axis, row[axis])].append(item)
        bins = {axis: {label: _summary(bucket) for label, bucket in buckets.items()}
                for axis, buckets in by_axis.items()}
        result.append(dict(source=source, arm=arm, run=run, window=window,
                           timeline=timeline(group), overall=_summary(items), bins=bins))
    return dict(schema="g1", clock="mono_seconds", quantile="nearest_rank", groups=result)
