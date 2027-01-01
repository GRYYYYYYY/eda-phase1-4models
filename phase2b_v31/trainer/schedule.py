"""Pure scheduling of eligible positions. No tokenizer, arm, or teacher data."""
import hashlib
import random
from functools import lru_cache
from bisect import bisect_right
from itertools import accumulate

PHASES = {'warmup':(0,32),'train':(32,128),'probe_warmup':(0,1),'probe':(1,4)}

@lru_cache(maxsize=16)
def _layout(items,seed,dev):
    if any(not isinstance(i,str) or type(n)!=int or n<=0 for i,n in items):
        raise ValueError('ids must identify nonempty eligible actions')
    items=list(items)
    # Warmup is fixed across seeds. Randomize the suffix only after the
    # complete action that spans the warmup cutoff to avoid reusing positions.
    random.Random(f'v31-warmup-{dev}').shuffle(items)
    cutoff = 1024 if dev else 32768
    boundary = bisect_right(tuple(accumulate(n for _,n in items)),cutoff-1)+1
    suffix=items[boundary:]
    stream=hashlib.sha256(f'v31-sft-{seed}-{dev}'.encode()).digest()
    random.Random(stream).shuffle(suffix)
    items[boundary:]=suffix
    ids,counts=zip(*items)
    offsets=tuple(accumulate(counts,initial=0))
    return ids,offsets

def plan(lengths,seed,step,phase):
    start,steps=PHASES[phase]
    if type(step)!=int or not 0<=step<steps or seed not in (17,29,43):
        raise ValueError('step or seed')
    dev=phase.startswith('probe')
    ids,bounds=_layout(tuple(sorted(lengths.items())),seed,dev)
    begin=1024*(start+step)
    if begin+1024>bounds[-1]:
        raise ValueError('insufficient eligible positions, do not duplicate short answers')
    out=[]
    while len(out)<1024:
        j=bisect_right(bounds,begin)-1
        end=min(begin+1024-len(out),bounds[j+1])
        out.extend((ids[j],p-bounds[j]) for p in range(begin,end))
        begin=end
    return out

def retain(positions,counts,sparse=False):
    """Replace the leading k positions in fixed 64-position fallback slots."""
    if len(positions)!=1024 or len(set(positions))!=1024:
        raise ValueError('require distinct positions')
    if any(type(k)!=int or not 0<=k<=64 for k in counts):
        raise ValueError('teacher length')
    if sparse:
        if len(counts)!=2:
            raise ValueError('one per stratum')
        counts=[counts[0],0,0,0,counts[1],0,0,0]
    if len(counts)!=8:
        raise ValueError('eight blocks')
    out=positions[:512]
    for j,k in enumerate(counts):
        offset=512+64*j
        out.extend(positions[offset+k:offset+64])
    return out
