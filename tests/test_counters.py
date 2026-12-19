import itertools
import random
import unittest

from converge.gcounter import GCounter, PNCounter


def random_gcounters(seed, n=3):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        c = GCounter("r%d" % i)
        for _ in range(rng.randint(0, 6)):
            c.increment(rng.randint(1, 9))
        for j in range(n):  # pretend we heard some stale gossip
            if rng.random() < 0.5:
                c.counts["r%d" % j] = max(c.counts.get("r%d" % j, 0), rng.randint(0, 5))
        out.append(c)
    return out


class TestGCounter(unittest.TestCase):
    def test_increment_and_value(self):
        c = GCounter("a")
        c.increment()
        c.increment(4)
        self.assertEqual(c.value, 5)
        self.assertRaises(ValueError, c.increment, -1)

    def test_merge_commutative(self):
        for seed in range(50):
            a, b, _ = random_gcounters(seed)
            ab = a.copy().merge(b)
            ba = b.copy().merge(a)
            self.assertEqual(ab, ba)
            self.assertEqual(ab.value, ba.value)

    def test_merge_associative_and_idempotent(self):
        for seed in range(50):
            a, b, c = random_gcounters(seed)
            left = a.copy().merge(b).merge(c)
            right = a.copy().merge(b.copy().merge(c))
            self.assertEqual(left, right)
            again = left.copy().merge(left).merge(a)
            self.assertEqual(again, left)

    def test_all_merge_orders_agree(self):
        reps = random_gcounters(7, n=4)
        results = set()
        for perm in itertools.permutations(reps):
            acc = GCounter("x")
            for r in perm:
                acc.merge(r)
            results.add(acc.value)
        self.assertEqual(len(results), 1)

    def test_state_round_trip(self):
        a = GCounter("a")
        a.increment(3)
        b = GCounter.from_state("b", a.to_state())
        self.assertEqual(a, b)


class TestPNCounter(unittest.TestCase):
    def test_increments_and_decrements_merge(self):
        a, b = PNCounter("a"), PNCounter("b")
        a.increment(5)
        b.decrement(2)
        a.decrement(1)
        a.merge(b)
        b.merge(a)
        self.assertEqual(a.value, 2)
        self.assertEqual(b.value, 2)
        self.assertEqual(a, b)
        self.assertEqual(PNCounter.from_state("c", a.to_state()).value, 2)


class TestCounterValidation(unittest.TestCase):
    def test_non_integer_amounts_rejected(self):
        for counter in (GCounter("a"), PNCounter("a")):
            for bad in (1.5, "2", True, None):
                with self.assertRaises(TypeError):
                    counter.increment(bad)
            self.assertEqual(counter.value, 0)
        with self.assertRaises(TypeError):
            PNCounter("a").decrement(0.5)

    def test_corrupt_states_rejected(self):
        for counts in ({"a": -1}, {"a": 1.5}, {"a": "3"}, {"a": True}):
            with self.assertRaises(ValueError):
                GCounter.from_state("x", {"counts": counts})
        with self.assertRaises(TypeError):
            GCounter("x", {1: 3})
        with self.assertRaises(ValueError):
            PNCounter.from_state("x", {"p": {"counts": {}}, "n": {"counts": {"a": -2}}})


if __name__ == "__main__":
    unittest.main()
