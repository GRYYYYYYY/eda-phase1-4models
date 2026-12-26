import unittest
from pair_budget import *

class Tests(unittest.TestCase):
    def test_probe(self):
        self.assertEqual(nominal(dict(zip(KEYS,(8,733,516,232)))),(59082,74475))
    def test_inflight(self):
        x=Account()
        booked=x.authorize(600000,8192)
        self.assertLessEqual(booked['reserve_micro'],SINGLE)
        with self.assertRaises(ValueError):x.authorize(10,1)
        with self.assertRaises(ValueError):x.settle({},10,1)
        with self.assertRaises(ValueError):x.settle(dict(zip(KEYS,(0,610000,0,20))),600000,8192)
        self.assertEqual(x.close()['inflight_micro'],booked['reserve_micro'])
        with self.assertRaises(ValueError):x.authorize(10,1)
    def test_highwater(self):
        x=Account(49*MILLION)
        x.snapshot(47*MILLION,96*MILLION)
        with self.assertRaisesRegex(ValueError,"slot_budget"):x.authorize(100,8192)
        with self.assertRaisesRegex(ValueError,"meter_reset"):x.snapshot(0,96*MILLION)
        x.snapshot(47*MILLION,100*MILLION)
        with self.assertRaisesRegex(ValueError,"pair_budget"):x.authorize(100,1)
    def test_limits(self):
        for a,b in ((600001,1),(1,8193),(0,1),(1,-1),(True,1)):
            with self.assertRaises(ValueError): reserve(a,b)
        x=Account()
        for _ in range(2):
            x.authorize(1200,4096)
            x.settle(dict(zip(KEYS,(2,1100,1,512))),1200,4096)
        self.assertEqual(x.used,2*padded(28*2+1100*56+2+512*140))
    def test_unknown(self):
        x=Account()
        x.authorize(300,60)
        for data in ((1,0,0,0),(1,-1,0,20),(1,0,0,61),(1.2,0,0,4)):
            with self.assertRaises(ValueError):x.settle(dict(zip(KEYS,data)),300,60)
        self.assertGreater(x.inflight,0)

class Carryover(unittest.TestCase):
    def test_protected_pair_hold(self):
        x=Account(52*MILLION)
        x.snapshot(20_931_334,72_931_334)
        self.assertEqual(x.authorize(369010,8192)['prior_pair_guard_micro'],72_931_334)
        self.assertLessEqual(72_931_334+x.inflight,PAIR)
        with self.assertRaisesRegex(ValueError,'prior_slot'):
            Account(52*MILLION+1)

    def test_member_contamination(self):
        x=Account(52*MILLION)
        x.snapshot(22_154_283,74_154_283)
        with self.assertRaisesRegex(ValueError,'slot_budget'):
            x.authorize(376540,8192)
        self.assertEqual(x.close()['inflight_micro'],0)

    def test_conservative_a_stop(self):
        x=Account()
        x.used=30_490_363
        self.assertEqual(reserve(344781,8192),24_830_791)
        with self.assertRaisesRegex(ValueError,'slot_budget'):
            x.authorize(344781,8192)
        self.assertEqual(x.close()['inflight_micro'],0)
