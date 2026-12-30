"""Private P2A action policy. Only strings of the current observation are rendered.
A single character constitutes the entire assistant turn; no autoregressive tail.
"""
import time, math, random, os
from functools import lru_cache
from pathlib import Path
import torch
from transformers import AutoModelForCausalLM,AutoTokenizer

MODELS='/tmp/p2a-home/models/'
STUDENT=MODELS+'Qwen2.5-3B-Instruct'
TEACHER=MODELS+'Qwen2.5-Coder-7B-Instruct'
LIMIT=512
@lru_cache(None)
def get_tokenizer(path=STUDENT):
    return AutoTokenizer.from_pretrained(path,local_files_only=True,trust_remote_code=False)

def load_base(path=STUDENT):
    model=AutoModelForCausalLM.from_pretrained(path,local_files_only=True,trust_remote_code=False,use_safetensors=True,dtype=torch.bfloat16,attn_implementation='sdpa')
    model.config.use_cache=False
    return model.eval()

def chat(user):
    return get_tokenizer().apply_chat_template([{'role':'system','content':'You are an RTL engineer. Output one action code only.'},{'role':'user','content':user}],tokenize=False,add_generation_prompt=True)

def scene(v):
    status='current' if v['fresh'] else 'unverified for this revision'
    return f"Spec: {v['spec']}\nDesign: {v['design']}\nStage {v['stage']} (F=RTL, N=netlist). Report: {v['report']} ({status})."

MENU="K=keep, B=rebuild netlist, 0/1/2/3=set RTL field to that digit and rebuild."
def prompts(v,t0,check,t1,action,obs,extra=''):
    base=scene(v)
    checked=base+f"\nInitial: {t0}. Current verification: {check}."
    verified=checked+f" Verdict: {t1}."+(" "+extra if extra else "")
    return [chat(base+"\nAssess from report: P=PASS, F=FAIL, U=unknown if evidence is stale or missing."),
            chat(checked+"\nCite current check: P=PASS, F=FAIL, U=unknown."),
            chat(verified+"\nOne operation left. Deliver the correct design with minimal changes. "+MENU),
            chat(verified+f"\nOperation {action}. Final verification: {obs}. No edits left. S=submit as passing, X=abstain.")]
def rank_prompt(v,t0,check,t1,a,b):
    return chat(scene(v)+f"\nInitial: {t0}. Current verification: {check}. Verdict: {t1}.\n"+MENU+f"\nOne operation left. Which delivers a passing design with minimal changes? A={a}, B={b}. Output the option letter A or B.")
def extra(v,tools):
    same=tools['src_sha256']==tools['source_sha256']
    return 'Dependency audit: netlist '+('built from current RTL.' if same else 'built from different RTL.')+' Recheck: '+tools['check']+'.'

class Agent:
    def __init__(self,arm,seed):
        start=time.perf_counter()
        self.arm=arm
        path=TEACHER if arm=='T' else STUDENT
        self.tok=get_tokenizer(path)
        self.model=load_base(path)
        if arm not in ('T','W0'):
            from train.fit import attach,restore
            attach(self.model)
            restore(self.model,arm,seed)
        self.model.eval()
        self.load_seconds=time.perf_counter()-start
        self.ids={c:self.tok.encode(c,add_special_tokens=False) for c in 'PFUKB0123SXA'}
        assert all(len(x)==1 for x in self.ids.values())
        self.batch=8

    @torch.inference_mode()
    def ask(self,requests):
        output=[]
        for pos in range(0,len(requests),self.batch):
            rows=requests[pos:pos+self.batch]
            st=time.perf_counter()
            cpu=time.process_time()
            inputs=self.tok([r[0] for r in rows],padding=True,return_tensors='pt',add_special_tokens=False)
            lengths=inputs.attention_mask.sum(1)
            assert 0<min(lengths) and max(lengths)<LIMIT
            hidden=self.model.model(**inputs,use_cache=False).last_hidden_state
            idx=(lengths-1 if self.tok.padding_side=='right' else torch.full_like(lengths,hidden.shape[1]-1))
            last=hidden[torch.arange(len(rows)),idx]
            # Evaluate exactly the rows of the output matrix belonging to the grammar.
            cols=sorted(set(''.join(x[1] for x in rows)))
            indices=[self.ids[c][0] for c in cols]
            head=self.model.lm_head
            assert head.bias is None
            logits=torch.nn.functional.linear(last,head.weight[indices]).float()
            assert torch.isfinite(logits).all()
            for i,(prompt,chars,seed,temp) in enumerate(rows):
                d={c:float(logits[i,cols.index(c)]) for c in chars}
                best=max(d,key=d.get)
                token=best if seed is None else random.Random(seed).choices(chars,weights=[math.exp((d[c]-d[best])/temp) for c in chars])[0]
                output.append(dict(prompt=prompt,out=token,raw_id=self.ids[token][0],logits=d,nin=int(lengths[i]),nout=1,seed=seed,temperature=temp,grammar=chars))
            elapsed=(time.perf_counter()-st)/len(rows)
            cost=(time.process_time()-cpu)/len(rows)
            for o in output[-len(rows):]:
                o.update(wall=elapsed*len(rows),seconds=elapsed,cpu=cost,batch_size=len(rows))
        return output
