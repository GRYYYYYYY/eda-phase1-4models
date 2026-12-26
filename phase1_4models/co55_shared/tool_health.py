"""Non-authoritative progress from a private read-only disk snapshot. Never read answers."""
import os,subprocess as sp,sys,json,tempfile
from pathlib import Path
from collections import Counter
from restore import root,scratch
stage=sys.argv[1]
assert stage in ('A','B')
d=scratch()
out=d/(stage+'.out')
uid=out.stat().st_uid
name=json.loads((root/stage/'binding.json').read_text())['attempt']
assert name.startswith('p1v2-gcd-CO55-r1-'+stage+'-') and uid>=200000
with tempfile.TemporaryDirectory(dir=d) as tmp:
    tmp=Path(tmp)
    clone=tmp/'snap'
    sp.run(['cp','--sparse=always','--reflink=auto',out,clone],check=True)
    os.chown(clone,uid,uid)
    os.chmod(tmp,0o711)
    def snap(f):
        return sp.run(['debugfs','-n','-R',f'cat /attempts/{name}/'+f,str(clone)],env={'PATH':'/usr/sbin:/usr/bin:/bin'},
                      user=uid,group=uid,extra_groups=[],capture_output=True,timeout=20).stdout
    def parse(f):
        rows=[]
        for l in snap(f).splitlines():
            try:rows.append(json.loads(l))
            except:pass
        return rows
    e=parse('public.jsonl')
    a=parse('private-tools.jsonl')
    import time,re,base64,hashlib
    print('restore',len((parse('restored.json') or [{}])[0].get('restored',{})),
          'isolated',bool(snap('trial/isolation.json')),'sealed',bool(snap('trial/agent_clock_end.json')),
          'graded',bool(snap('trial/verifier/rubric_result.json')),'exception',bool(snap('trial/exception.txt')))
    tool=0
    for k,x in enumerate(a):
        if x['event']!='start':continue
        tool+=1
        if k+6<len(a):continue
        cmd=x['command'].lower()
        end=a[k+1] if k+1<len(a) and a[k+1]['event']=='result' else {}
        tags=[i for i in ('nohup','sleep','timeout','openroad','iverilog','vvp','yosys','flow.tcl','route','synth','checkpoint','sta ','floorplan','gds','odb','def ','sta ','report_','sed ','python','tclsh','pgrep','tail','cat >','make ','klayout','magic ') if i in cmd]
        delay=re.findall(r'(?:sleep|timeout)\s+(?:-[a-z]+\s+)?[0-9]+[msh]?',cmd)[:3]
        text=end.get('stdout','')+'\n'+end.get('stderr','')
        flags=re.findall(r'(?i)\b(?:exit|rc|status)\s*[:=]\s*-?\d{1,3}\b|\[ERROR [A-Z]{2,6}-\d+\]|ALL TESTS PASSED|\bFAILED\b|\b(?:unknown|invalid) command\b',text)[:3]
        print(tool,','.join(tags[:9]),delay,round(end.get('timestamp',time.time())-x['timestamp']),end.get('exit','active'),flags)
    latest=parse('recovery/latest.json')
    if latest:
        row=latest[0]
        point=row['point']
        if re.fullmatch('[0-9a-f]{64}',point):
            b=snap('recovery/'+point+'.point')
            if hashlib.sha256(b).hexdigest()==point:
                members=json.loads(b)['files']
                print('snapshot',row['progress']['completed_tools'],len(members),dict(Counter(k.split('.')[-1] for k in members if k.endswith(('.odb','.gds','.def','.spef','.rpt')))))
