"""One-way stateless policy over visible fields. No case files mounted."""
from .engine import Agent,torch,prompts
import time,sys,json,re,os,resource
from train.fit import attach,active,copy_adapter,toggle
def send(d):
    print(json.dumps(d,allow_nan=False),flush=True)
def main():
    for p in ('blind','teacher','data','judge','control','eval','train/sft.jsonl','/tmp/p2a-home/models/Qwen2.5-Coder-7B-Instruct'):
        assert not os.path.exists(p),p
    a=Agent('W0',0)
    attach(a.model)
    a.model.eval()
    send(dict(load=a.load_seconds))
    for raw in sys.stdin:
        item=json.loads(raw)
        if 'activate' in item:
            key=item['activate']
            assert re.fullmatch('[0-9a-f]{16}',key)
            start=time.monotonic()
            weights=torch.load('/adapters/'+key,map_location='cpu',weights_only=True)
            if weights is not None:copy_adapter(active(a.model),weights)
            toggle(a.model,weights is not None)
            a.model.eval()
            del weights
            send(dict(load=time.monotonic()-start))
        else:
            req=[]
            j=item['step']
            assert 0<=j<=3 and len(item['requests'])<=8
            for v,prev,extra in item['requests']:
                assert set(v)=={'spec','design','report','stage','fresh'}
                assert isinstance(extra,str) and len(prev)==[0,2,3,5][j]
                prompt=prompts(v,*(prev+['']*(5-len(prev))),extra=extra)[j]
                req.append((prompt,['PFU','PFU','KB0123','SX'][j],None,1.))
            send(a.ask(req))
            del req
        del item
    print('worker maxrss KiB',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,file=sys.stderr)
if __name__=='__main__':main()
