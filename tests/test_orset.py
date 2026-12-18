import random
import unittest

from converge.orset import ORSet


def clone(s, rid):
    return ORSet.from_state(rid, s.to_state())


class TestORSet(unittest.TestCase):
    def test_add_remove_readd(self):
        s = ORSet("a")
        s.add("x")
        self.assertIn("x", s)
        s.remove("x")
        self.assertNotIn("x", s)
        s.add("x")
        self.assertIn("x", s)
        self.assertEqual(s.elements(), ["x"])

    def test_concurrent_add_wins_over_remove(self):
        a = ORSet("a")
        a.add("x")
        b = clone(a, "b")
        a.remove("x")          # a removes the x it has seen
        b.add("x")             # b concurrently adds x again
        a2, b2 = clone(a, "a"), clone(b, "b")
        a.merge(b2)
        b.merge(a2)
        self.assertIn("x", a)
        self.assertIn("x", b)

    def test_remove_of_observed_add_propagates(self):
        a = ORSet("a")
        a.add("y")
        b = clone(a, "b")
        b.remove("y")
        a.merge(b)
        self.assertNotIn("y", a)

    def test_remove_unseen_element_is_noop(self):
        a, b = ORSet("a"), ORSet("b")
        b.remove("z")
        a.add("z")
        a.merge(b)
        self.assertIn("z", a)

    def test_merge_laws(self):
        rng = random.Random(3)
        for _ in range(40):
            reps = [ORSet("r%d" % i) for i in range(3)]
            for _ in range(15):
                r = rng.choice(reps)
                e = rng.choice("abc")
                if rng.random() < 0.6:
                    r.add(e)
                else:
                    r.remove(e)
                if rng.random() < 0.3:
                    x, y = rng.sample(reps, 2)
                    x.merge(clone(y, y.replica_id))
            a, b, c = (clone(r, r.replica_id) for r in reps)
            ab = clone(a, "q").merge(b)
            ba = clone(b, "q").merge(a)
            self.assertEqual(ab, ba)
            self.assertEqual(clone(ab, "q").merge(c), clone(a, "q").merge(clone(b, "q").merge(c)))
            self.assertEqual(clone(ab, "q").merge(ab), ab)

    def test_counter_resumes_after_state_reload(self):
        a = ORSet("a")
        t1 = a.add("x")
        a2 = ORSet.from_state("a", a.to_state())
        t2 = a2.add("x")
        self.assertNotEqual(t1, t2)


if __name__ == "__main__":
    unittest.main()
