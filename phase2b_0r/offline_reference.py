"""Independent CPU references for tests. No datasets, provider SDKs or live job inputs."""
from fractions import Fraction
from hashlib import sha256


def allocate(mode, step, spent, lengths):
    """Largest-remainder allocation, with ties decided by the earlier slot."""
    if mode not in ("dose", "main") or type(step) is not int or type(spent) is not int:
        raise ValueError("mode or cursor")
    if type(lengths) not in (tuple, list) or len(lengths) not in ((2,) if mode == "dose" else (2, 8)):
        raise ValueError("arity")
    if any(type(m) is not int or not 0 <= m <= 512 for m in lengths):
        raise ValueError("length")
    steps = 32 if mode == "dose" else 128
    prior = min(step - 1, 24) * 8 if mode == "dose" else (step - 1) * 64 * len(lengths)
    if not (1 <= step <= steps and 0 <= spent <= prior):
        raise ValueError("time or carry")
    k = [min(64, m) for m in lengths]
    if mode == "dose" and sum(k):
        quota = min(sum(k), 8 * min(step, 24) - spent)
        shares = [Fraction(n * quota, sum(k)) for n in k]
        k = [int(s) for s in shares]
        order = sorted(range(len(k)), key=lambda i: (k[i] - shares[i], i))
        for i in order[:quota - sum(k)]:
            k[i] += 1
    return [[int(Fraction(2*j + 1, 2*n) * m) for j in range(n)] for n, m in zip(k, lengths)]


def features(visits, seed, step):
    """Mirror the v3.3 test protocol's float round trip, then score with rational arithmetic."""
    ticks = []
    for row in visits:
        u = Fraction(str(float(row["U"])))
        value = 4*u + 3*row["F"] + 2*row["D"] + row["R"]
        ticks.append(int(value * 10**8 + Fraction(1, 2)))
    order, random, critical, ties = [], [], [], []
    for layer in range(2):
        def key(i):
            return sha256(f"p2b0r-v1|{seed}|{step}|{layer}|{i % 4}".encode()).digest()
        perm = sorted(range(4*layer, 4*layer + 4), key=key)
        ranked = sorted(perm, key=ticks.__getitem__, reverse=True)
        order.append(perm)
        random.append(perm[0])
        critical.append(ranked[0])
        ties.append(sum(ticks[i] == ticks[ranked[0]] for i in perm))
    return dict(order=order, random=random, critical=critical, top_count=ties, ticks=ticks)


def check_trajectory_order(rows):
    """Both replies must precede the next selection. Input rows are synthetic B packets."""
    if len(rows) != 8:
        raise ValueError("pilot length")
    previous = 0
    seen = set()
    for step, row in enumerate(rows, start=1):
        selection = row["selection_seq"]
        if row["arm"] != "B" or row["step"] != step or selection <= previous:
            raise ValueError("trajectory order")
        if len(row["blocks"]) != 2 or row["sft"] + sum(b["k"] for b in row["blocks"]) != 1024:
            raise ValueError("slot count")
        for layer, block in enumerate(row["blocks"]):
            if block["slot"] != f"pilot.17.B.{step}.{layer}" or block["teacher_seq"] <= selection:
                raise ValueError("reply binding")
            if block["teacher_seq"] in seen:
                raise ValueError("duplicate response")
            seen.add(block["teacher_seq"])
        previous = max(seen)
