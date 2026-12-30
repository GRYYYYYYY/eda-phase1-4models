"""Host-side Harbor BaseAgent. The runner owns start, seal, verifier and cleanup."""
import asyncio, importlib.metadata, json, os, sys, time
from pathlib import Path
from harbor.agents.base import BaseAgent
import core, direct, gcd_guard, life, session
from minimal import commit, digest

ARM=57600
TOOL=5400
ATLAS="f3bbecdc3f7805ac51711cc6afc59c52d3067754"
PROMPTS={"A":"0e78d2811c3cb539f784221c0d2f40d4cbe821025f9db3f786359414abb69d6a",
         "B":"435ece86213cbc08f2812e5dad7665041fb71da59018ea7522354062bb5018fb"}


def read(p):
    return json.loads(p.read_bytes())


def prompt(arm):
    slot,=[x for x in core.SLOTS if x['run_id']=='p1v2-gcd-CO55-r1-'+arm]
    assert (core.plan.PIN==ATLAS and slot['condition']==arm and slot['design']=='gcd' and
            slot['requested_effort']=='high' and slot['training_use']=='evaluation_only' and
            slot['max_seconds']=='57600' and slot['checkpoint_cap']=='12')
    raw=core.prompt(slot)
    assert digest(raw)==PROMPTS[arm]
    return raw


class NativeAgent(BaseAgent):
    """The sole executable entry here is OfflineAgent. No paid authorization is bundled."""
    @staticmethod
    def name():return "atlas-native-cli"

    def version(self):return "2.1.355"

    def __init__(self,*args,attempt,arm,**kwargs):
        super().__init__(*args,**kwargs)
        if self.model_name!=direct.MODEL or arm not in PROMPTS:raise ValueError("slot")
        self.out=Path(attempt).resolve(strict=True)
        self.arm=arm
        self.tool_limit=TOOL
        self.arm_limit=ARM
        self.binroot=Path(os.environ["SUP_BIN"])
        self.permit=lambda:False

    async def setup(self,environment):
        from ic_atlas_harbor.digital.runner import GuardedDockerEnvironment
        from runtime import isolation, docker, identity, provenance
        if not __debug__ or not isinstance(environment,GuardedDockerEnvironment) or environment._reference_check is not None:
            raise RuntimeError("untrusted trial")
        td=environment.trial_paths.trial_dir.resolve()
        if td!=self.out/"trial" or str(self.out)!=os.environ.get("SUP_ATTEMPT"):
            raise RuntimeError("attempt mismatch")
        policy=read(td/"execution_policy.json")
        assert policy["mode"]=="solving-rollout" and not policy["solution_injection_authorized"]
        assert read(td/'runtime_config.json')==dict(budget_n=12,storage_mb=30720,trajectory_axis='agent_cpu_end_v1',work_budget_enabled=False,work_slot_cpu_s=0)
        iso=read(td/"isolation.json")
        self.cid=iso["container_id"]
        assert iso["context_sha256"]==identity.EXPECTED
        meta=json.loads(docker("inspect",self.cid))[0]
        limits=isolation(meta)
        image=provenance.digest_layers(iso['actual_image_id'],docker)
        assert image['rootfs']==os.environ["SUP_IMAGE"]
        assert importlib.metadata.version("harbor")=="0.21.0"
        assert "ANTHROPIC_AUTH_TOKEN" not in os.environ
        self.body=prompt(self.arm)
        assert all(digest(prompt(a))==PROMPTS[a] for a in PROMPTS)
        slot=dict(design="gcd")
        await gcd_guard.require_inputs(environment,slot)
        check=await environment.exec(command='test "$(id -u)" = 2000 && test "$(ls /sys/class/net)" = lo && ! env | cut -d= -f1 | grep -Eiq "token|api_key|password|secret" && test ! -r /auth && test ! -r /run/docker.sock && test ! -r /tests && test ! -r /solution',cwd="/app",user="ic_atlas",timeout_sec=20)
        assert check.return_code==0
        loaded={p.name:digest(p.read_bytes()) for p in map(lambda m:Path(m.__file__).resolve(),(session,life,direct,gcd_guard,core,sys.modules["minimal"],sys.modules[__name__]))}
        assert all(read(self.out/'pins.json')['code'][name]==sha for name,sha in loaded.items())
        commit(self.out/"setup.json",dict(limits=limits,context=iso["context_sha256"],image=image['rootfs'],loaded=loaded,
               client=read(self.out/'pins.json')['cli'],arm=self.arm,prompt=digest(self.body),prompts= PROMPTS,offline=os.environ.get("SUP_OFFLINE")=="1"))

    def upstream(self):
        raise PermissionError("no active authorization")

    def diagnostic(self,**values):
        pass

    async def run(self,instruction,environment,context):
        start=read(self.out/"trial/agent_clock_start.json")["start"]["mono_ns"]
        deadline=start/1e9+self.arm_limit
        if deadline<=time.monotonic():raise asyncio.TimeoutError("closed")
        commit(self.out/"clock.json",dict(origin_ns=start,deadline=deadline,tool_limit=self.tool_limit,limit=self.arm_limit))
        tools=life.Tools(environment,self.cid,deadline,self.tool_limit)
        def allow():
            return (self.permit() and not environment.agent_phase_closed and not environment._sealed and
                    not (self.out/'trial/agent_clock_end.json').exists())
        with self.upstream() as (base,token):
            await session.session(self.out,base,token,self.body,self.binroot,tools,deadline,allow,self.diagnostic)
