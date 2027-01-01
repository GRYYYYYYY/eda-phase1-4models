"""Small synthetic CPU diagnostic. Outputs aggregate counts only."""
from .test_train import Training,Student,scope,packet
from . import step,batch
from .targets import canonical,digest
from .alloc import layout

def demo():
    Training.setUpClass()
    fixture=Training()
    arms={}
    for arm in "ABCDE":
        b=fixture.prepared(arm)
        m=Student()
        opt=step.optimizer(m)
        result=step.update(m,opt,b,digest(b),step.fingerprint(step.params(m)))
        metrics=result["metrics"]
        replay=step.replay(m,opt,b,result,1e-9) if b["k"] else None
        arms[arm]=dict(sft=b["sft"],teacher=b["k"],iteration=metrics["iteration"],
                       teacher_grad=metrics["teacher_grad"],postclip=metrics["postclip"],
                       shift=replay["effective_shift"] if replay else None,
                       repeated_error=replay["repeat_noise"] if replay else None,
                       saved_grad_error=replay["saved_gradient_error"] if replay else None)
    dose={}
    for arm in "ABCDE":
        total=0
        for n in range(1,33):
            p=[] if arm=="A" else [[],[]] if arm=="B" else [[1],[2]] if arm=="C" else [
                list(range(1,66)),list(range(1,143))]
            x=layout(arm,"dose",n,total,p)
            total+=sum(x["k"])
        dose[arm]=dict(teacher=total,sft=32768-total,missing=192-total if arm!="A" else None)
    return dict(synthetic=True,mode="CPU_ONLY",one_step=arms,dose_counts_only=dose,
                real_training=False,qualification=False)

if __name__=="__main__":
    print(canonical(demo()))
