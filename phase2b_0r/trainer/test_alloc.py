"""Compare the integer trainer allocator to the standalone rational reference."""
import random
import unittest
from .alloc import allocate, layout
from offline_reference import allocate as reference


class Allocation(unittest.TestCase):
    def test_against_reference(self):
        ref=reference
        # All integer two-slot capacities, tied remainders, no quota and carry-over.
        for a in range(65):
            for b in range(65):
                for spent in (0,64,127,184,190,191,192):
                    self.assertEqual(allocate("dose",25,spent,[a,b]),ref("dose",25,spent,[a,b]))
        rng=random.Random(17)
        for i in range(6000):
            mode="dose" if i%2 else "main"
            t=rng.randint(1,32 if mode=="dose" else 128)
            lengths=[rng.randint(0,512) for _ in range(2 if i%4 else 8)]
            maximum=8*min(t-1,24) if mode=="dose" else 64*len(lengths)*(t-1)
            spent=rng.randint(0,maximum)
            self.assertEqual(allocate(mode,t,spent,tuple(lengths)),ref(mode,t,spent,lengths))

    def test_bad_protocol(self):
        ref=reference
        for args in (("pilot",1,0,[0,1]),("dose",True,0,[1,2]),("dose",33,0,[1,2]),
                     ("main",1,1,[1,2]),("main",129,0,[1,1]),("dose",1,False,[1,1]),
                     ("dose",2,9,[1,2]),("dose",32,193,[1,1]),("dose",1,0,[1]*8),
                     ("dose",2,1,[1.,1]),("main",1,0,[True,1]),("main",1,0,[513,1]),
                     ("main",1,0,[0,-1]),("main",1,0,"12")):
            for fn in allocate,ref:
                self.assertRaises(ValueError,fn,*args)

    def test_direct_stratification_and_history(self):
        self.assertEqual(allocate("dose",1,0,[12,4]),[[1,3,5,7,9,11],[1,3]])
        self.assertEqual(list(map(len,allocate("dose",25,191,[16,16]))),[1,0])
        picks=allocate("dose",1,0,[142,12])[0]
        self.assertNotEqual(picks,[allocate("main",1,0,[142,12])[0][j] for j in
                                   allocate("dose",1,0,[64,12])[0]])
        spent={a:0 for a in "ABCDE"}
        for n in range(1,33):
            for a in "ABCDE":
                pos=[] if a=="A" else [[],[]] if a=="B" else [[1],[2]] if a=="C" else [
                    list(range(1,66)),list(range(1,143))]
                x=layout(a,"dose",n,spent[a],pos)
                spent[a]+=sum(x["k"])
                self.assertLessEqual(spent[a],8*min(n,24))
                self.assertEqual(sum(x["k"])+x["sft"],1024)
        self.assertEqual(spent,dict(A=0,B=0,C=64,D=192,E=192))
