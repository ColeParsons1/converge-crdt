import unittest

from converge.lww import HybridLogicalClock, LWWRegister


class ManualClock:
    def __init__(self, t=1000):
        self.t = t

    def __call__(self):
        return self.t


class TestHLC(unittest.TestCase):
    def test_monotonic_when_physical_clock_stalls_or_goes_back(self):
        pc = ManualClock(100)
        hlc = HybridLogicalClock("a", pc)
        stamps = [hlc.now()]
        for t in (100, 100, 90, 50, 120, 119):
            pc.t = t
            stamps.append(hlc.now())
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(len(set(stamps)), len(stamps))
        self.assertEqual(stamps[-1][0], 120)  # wall follows physical forward

    def test_receive_orders_after_remote(self):
        a = HybridLogicalClock("a", ManualClock(1000))
        b = HybridLogicalClock("b", ManualClock(500))  # b's clock is far behind
        sent = a.now()
        got = b.update(sent)
        self.assertGreater(got, sent)
        self.assertGreater(b.now(), sent)

    def test_equal_walls_take_max_logical(self):
        a = HybridLogicalClock("a", ManualClock(10))
        a.now(); a.now()
        b = HybridLogicalClock("b", ManualClock(10))
        r = b.update(a.now())
        self.assertEqual(r[:2], (10, 3))


class TestLWWRegister(unittest.TestCase):
    def test_later_write_wins_both_ways(self):
        pa, pb = ManualClock(100), ManualClock(100)
        a, b = LWWRegister("a", clock=pa), LWWRegister("b", clock=pb)
        a.set("first")
        pb.t = 105
        b.set("second")
        a2, b2 = LWWRegister("x").load_state(a.to_state()), LWWRegister("y").load_state(b.to_state())
        a.merge(b2)
        b.merge(a2)
        self.assertEqual(a.get(), "second")
        self.assertEqual(b.get(), "second")
        self.assertEqual(a, b)

    def test_concurrent_same_time_tiebreak_by_node_is_deterministic(self):
        a, b = LWWRegister("a", clock=ManualClock(7)), LWWRegister("b", clock=ManualClock(7))
        a.set("from a")
        b.set("from b")
        x = LWWRegister("x").merge(a).merge(b)
        y = LWWRegister("y").merge(b).merge(a)
        self.assertEqual(x.get(), "from b")
        self.assertEqual(y.get(), "from b")

    def test_causal_overwrite_wins_despite_slow_clock(self):
        fast = LWWRegister("fast", clock=ManualClock(5000))
        slow = LWWRegister("slow", clock=ManualClock(10))
        fast.set("v1")
        slow.merge(fast)       # slow has now seen v1 ...
        slow.set("v2")         # ... so its write must be ordered after it
        fast.merge(slow)
        self.assertEqual(fast.get(), "v2")

    def test_merge_idempotent(self):
        a = LWWRegister("a", clock=ManualClock(3))
        a.set(42)
        before = (a.get(), a.timestamp)
        a.merge(a)
        self.assertEqual((a.get(), a.timestamp), before)


class TestLWWLoadState(unittest.TestCase):
    def test_write_after_reload_beats_the_loaded_write(self):
        # replica "a" wrote at wall time 5000, persisted, and restarts on a
        # machine whose clock reads 1000
        before = LWWRegister("a", clock=ManualClock(5000))
        before.set("old")
        saved = before.to_state()
        restarted = LWWRegister("a", clock=ManualClock(1000)).load_state(saved)
        restarted.set("new")
        self.assertGreater(restarted.timestamp, tuple(saved["timestamp"]))
        # a peer still holding the old write must not revert it
        peer = LWWRegister("b", clock=ManualClock(0)).load_state(saved)
        restarted.merge(peer)
        peer.merge(restarted)
        self.assertEqual((restarted.get(), peer.get()), ("new", "new"))


if __name__ == "__main__":
    unittest.main()
