"""Accept a real CLI loopback exercise only after native truncation handling and scoring."""
import json
import subprocess
from audit import exports, tools, scores, here, core, channel
from checks import save, file_pins
from review_budget import verify, charges

vm=here/'dry1'
assert __debug__
subprocess.run(['sha256sum','--quiet','-c','RAW_SHA256SUMS'],cwd=vm,check=True)
assert "STOP_HANDLER_VERIFIED" in (here/"dry1.log").read_text()
assert core.load(vm/'closed.json')['rc']==0
p=exports(vm)
assert core.load(vm/'closed.json')['requests']==2
trace=core.load(vm/'trace.json')
assert [r['tool_return'] for r in trace]==[False,True]
assert all(r['model']==channel.MODEL and r['exact_prompt'] and r['effort']=='high' for r in trace)
t=tools(p)
assert t['tool_events']==1 and t['nonzero_exits']==t['unreturned_tools']==0
s=scores(p)
assert not s['final_qualified'] and s['final_quality_score']==s['OTQ']==0 and s['sealed']
assert core.load(p/'relay-stop.json')==dict(seq=2,reason="max_tokens",inflight=0)
events=[json.loads(l)['type'] for l in (p/'public.jsonl').read_text().splitlines()]
assert events.count("output_limited")==1 and "final" not in events and "budget_stopped" not in events
slot=pair=0
for seq,stop in enumerate(("tool_use","max_tokens"),1):
    row=core.load(vm/f"result-{seq}.json")
    assert row["requested_output"]==row["max_output"]==32768 and row["stop_reason"]==stop
    verify(row,slot,pair,0)
    a,b=charges(row)
    slot+=a
    pair+=b
meter=core.load(vm/'fixture-ledger.json')
assert meter['slot_usage_micro']==slot and meter['usage_guard_micro']==pair
assert meter['inflight_micro']==meter['slot_inflight_micro']==0
assert not list((here/'attempts').iterdir())
result=dict(fixture=True,provider_posts=0,tool=t,score=s,pins=file_pins(),terminal="output_limited")
if (here/'checked.json').exists():
    assert result==core.load(here/'checked.json')
else:
    save(here/'checked.json',result)
print("SEALED_GRADED_NO_PROVIDER", s["agent_seconds"], s["verifier_seconds"])
