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


class TestORSetElements(unittest.TestCase):
    def test_tuple_elements_survive_json_round_trip(self):
        import json
        a = ORSet("a")
        a.add(("point", 1, 2))
        a.add(("nested", ("x", None)))
        a.add("plain")
        b = ORSet.from_state("b", json.loads(json.dumps(a.to_state())))
        self.assertIn(("point", 1, 2), b)
        self.assertIn(("nested", ("x", None)), b)
        self.assertEqual(b.elements(), a.elements())
        b.remove(("point", 1, 2))
        a.merge(b)
        self.assertNotIn(("point", 1, 2), a)

    def test_unserializable_elements_rejected(self):
        s = ORSet("a")
        for bad in ([1, 2], {"k": 1}, {1}, object(), ("ok", [1])):
            with self.assertRaises(TypeError):
                s.add(bad)
        self.assertEqual(len(s), 0)


class TestORSetCausalContext(unittest.TestCase):
    def test_removed_dots_leave_only_the_version_vector(self):
        a = ORSet("a")
        for _ in range(5):
            a.add("x")
        a.remove("x")
        self.assertEqual(a.entries, {})
        self.assertEqual(a.vv, {"a": 5})
        self.assertEqual(a.to_state(), {"entries": {}, "vv": {"a": 5}})

    def test_stale_replica_cannot_resurrect_removed_element(self):
        a, stale = ORSet("a"), ORSet("b")
        a.add("x")
        stale.merge(a)          # stale copy still holds x's dot
        a.remove("x")
        a.merge(stale)
        self.assertNotIn("x", a)
        stale.merge(a)
        self.assertNotIn("x", stale)

    def test_restart_does_not_reuse_removed_dots(self):
        import json
        a = ORSet("a")
        a.add("x")
        a.remove("x")           # dot (a, 1) survives only in the context
        restarted = ORSet.from_state("a", json.loads(json.dumps(a.to_state())))
        self.assertEqual(restarted.add("y"), ("a", 2))
        self.assertIn("y", restarted)

    def test_legacy_tombstone_states_still_load(self):
        legacy = {"entries": {"'x'": ["x", [["a", 1], ["b", 1]]],
                              "'y'": ["y", [["a", 2]]]},
                  "tombstones": [["a", 1], ["a", 2]], "counter": 2}
        s = ORSet.from_state("a", legacy)
        self.assertEqual(s.elements(), ["x"])
        self.assertEqual(s.entries["x"], {("b", 1)})
        self.assertEqual(s.vv, {"a": 2, "b": 1})
        self.assertEqual(s.add("z"), ("a", 3))

    def test_state_stays_small_under_add_remove_churn(self):
        import json
        a, b = ORSet("a"), ORSet("b")
        for i in range(2000):
            r = a if i % 2 else b
            r.add("k%d" % (i % 10))
            r.remove("k%d" % ((i + 3) % 10))
            if i % 50 == 0:
                a.merge(b)
                b.merge(a)
        a.merge(b)
        self.assertLess(len(json.dumps(a.to_state())), 1500)


if __name__ == "__main__":
    unittest.main()
