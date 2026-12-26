"""CO55 first-pair price guard. Monetary amounts are integer micro-CNY."""
from decimal import Decimal, ROUND_CEILING

MILLION = 1_000_000
PAIR, SLOT, SINGLE = 100*MILLION, 48*MILLION, 42*MILLION
BYTES, MAX_OUT = 600_000, 8192
KEYS = ("input_tokens","cache_creation_input_tokens","cache_read_input_tokens","output_tokens")

def require(ok, code):
    if not ok:
        raise ValueError(code)

def ceil(value):
    v=Decimal(str(value))
    require(v.is_finite() and v>=0, "invalid_amount")
    return int(v.to_integral_value(rounding=ROUND_CEILING))

def nominal(usage):
    normal,created,read,out=[usage[k] for k in KEYS]
    require(all(type(x) is int and x>=0 for x in (normal,created,read,out)), "invalid_usage")
    require(normal+created+read>0 and out>0,"empty_usage")
    other=28*normal+140*out+(14*read+9)//10
    return other+35*created,other+56*created

def padded(amount):
    return (6*amount+4)//5+10_000

def reserve(size,maximum):
    require(type(size) is int and 0<size<=BYTES,"input_cap")
    require(type(maximum) is int and 0<maximum<=MAX_OUT,"output_cap")
    amount=padded((size+4096)*56+maximum*140)
    require(amount<=SINGLE,"request_cap")
    return amount

class Account:
    def __init__(self,previous=0):
        require(type(previous) is int and 0<=previous<=PAIR-SLOT,"prior_slot")
        self.previous=previous
        self.inflight=self.used=self.aggregate=self.total_delta=0
        self.stopped=False

    def snapshot(self,delta,pair_delta):
        require(type(delta) is int and type(pair_delta) is int and delta>=self.aggregate
                and pair_delta>=self.total_delta and pair_delta>=delta,"meter_reset")
        self.aggregate,self.total_delta=delta,pair_delta

    def authorize(self,size,maximum):
        require(not self.stopped and not self.inflight,"unresolved")
        pending=reserve(size,maximum)
        prior=max(self.aggregate,self.used)
        require(prior+pending<=SLOT,"slot_budget")
        total=max(self.previous+prior,self.total_delta)
        require(total+pending<=PAIR,"pair_budget")
        self.inflight=pending
        return dict(reserve_micro=pending,prior_guard_micro=prior,prior_pair_guard_micro=total,
                    delta_micro=self.aggregate,pair_delta_micro=self.total_delta)
    
    def settle(self,usage,size,maximum):
        require(self.inflight and self.inflight==reserve(size,maximum),"no_reserve")
        low,high=nominal(usage)
        require(sum(usage[k] for k in KEYS[:3])<=size+4096 and usage[KEYS[-1]]<=maximum,"usage_bounds")
        guard=padded(high)
        require(guard<=self.inflight,"reserve_exceeded")
        self.inflight=0
        self.used+=guard
        return dict(estimate_low_micro=low,estimate_high_micro=high,booked_micro=guard)

    def close(self):
        self.stopped=True
        return dict(guard_micro=max(self.aggregate,self.used)+self.inflight,
                    usage_guard_micro=self.used,inflight_micro=self.inflight,
                    delta_micro=self.aggregate,pair_delta_micro=self.total_delta)
