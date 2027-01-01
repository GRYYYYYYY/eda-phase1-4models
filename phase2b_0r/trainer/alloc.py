"""Exact integer quotas per arm. The inputs are counts, never token IDs."""
def allocate(mode: str, step: int, spent: int, lengths: list[int] | tuple[int, ...]) -> list[list[int]]:
    """Return indices in each original ordered list of eligible positions."""
    if type(mode) is not str or mode not in {"main", "dose"}:
        raise ValueError("allocation mode")
    dose = mode == "dose"
    if type(step) is not int or step < 1 or step > (32 if dose else 128):
        raise ValueError("step")
    if type(lengths) not in (list, tuple) or not (len(lengths) == 2 or (not dose and len(lengths) == 8)):
        raise ValueError("slots")
    if any(type(n) is not int or n < 0 or n > 512 for n in lengths):
        raise ValueError("eligible count")
    bound = min(192, 8 * (step - 1)) if dose else (step - 1) * 64 * len(lengths)
    if type(spent) is not int or spent < 0 or spent > bound:
        raise ValueError("spent before step")
    quota = [min(n, 64) for n in lengths]
    if dose and sum(quota):
        cap = sum(quota)
        budget = min(cap, min(192, 8 * step) - spent)
        # Two slots only. Complementary fractional parts sum to one.
        # Round the first share to nearest with exact ties going to slot zero.
        left = (2 * budget * quota[0] + cap) // (2 * cap)
        quota = [left, budget - left]
    return [[(j * n + n // 2) // k for j in range(k)]
            for n, k in zip(lengths, quota, strict=True)]


def layout(arm, mode, step, spent, positions):
    """Map original eligible target positions and frozen SFT offsets to this update."""
    if arm not in ("A", "B", "C", "D", "E") or type(positions) not in (tuple, list):
        raise ValueError("layout")
    if arm=="A":
        if positions or type(spent) is not int or spent!=0 or mode not in ("main","dose") or \
                type(step) is not int or not 1<=step<=(32 if mode=="dose" else 128):
            raise ValueError("ordinary SFT only")
        offsets=[]
    else:
        if len(positions)!=2 or any(type(p) not in (tuple,list) or
                any(type(i) is not int or i<=0 for i in p) or
                sorted(set(p))!=list(p) for p in positions):
            raise ValueError("absolute targets")
        offsets=allocate(mode,step,spent,list(map(len,positions)))
    targets=[[p[j] for j in chosen] for p,chosen in zip(positions,offsets,strict=True)]
    k=list(map(len,targets))
    keep=list(range(1024))
    for i,n in reversed(list(enumerate(k))):
        start=896+64*i
        del keep[start:start+n]
    return dict(m=list(map(len,positions)),k=k,offsets=offsets,targets=targets,
                sft_offsets=keep,sft=len(keep))


def check_packet(p, spent, positions):
    """Recompute the SEL packet's counts and physical positions from original eligible lists."""
    g=p["gate"]
    if g["group"] not in ("pilot","main","dose") or type(g["seed"]) is not int or g["seed"] not in (17,29,43):
        raise ValueError("group")
    result=layout(g["arm"],"dose" if g["group"]=="dose" else "main",g["step"],spent,positions)
    if (type(g["sft"]) is not int or g["sft"]!=result["sft"] or
            list(p["sft_offsets"])!=result["sft_offsets"] or
            any(type(j) is not int for j in p["sft_offsets"]) or
            len(g["blocks"])!=len(p["targets"]) or len(g["blocks"])!=len(positions)):
        raise ValueError("SFT mismatch")
    for i,b in enumerate(g["blocks"]):
        row=p["targets"][i]
        actual=[] if row is None else list(row["positions"])
        key=f'{g["group"]}.{g["seed"]}.{g["arm"]}.{g["step"]}.{i}'
        if (b["slot"]!=key or (row is None)!=(result["k"][i]==0) or
                type(b["id"]) is not int or b["id"]!=g["indices"][i] or
                (g["arm"]=="B" and b["id"]!=i) or
                type(b["m"]) is not int or b["m"]!=result["m"][i] or
                type(b["k"]) is not int or b["k"]!=result["k"][i] or
                b["accepted"] is not bool(b["m"]) or
                (g["arm"]=="B" and b["success"] is not True and b["m"]) or
                any(type(j) is not int for j in actual) or actual!=result["targets"][i]):
            raise ValueError("teacher mismatch")
    return result
