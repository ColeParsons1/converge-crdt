import itertools
import json
import random
import unittest

from converge.vclock import VersionVector, BEFORE, AFTER, EQUAL, CONCURRENT


class TestVersionVector(unittest.TestCase):
    def test_compare_cases(self):
        a = VersionVector({"a": 2, "b": 1})
        self.assertEqual(a.compare(VersionVector({"a": 2, "b": 1})), EQUAL)
        self.assertEqual(a.compare(VersionVector({"a": 1})), AFTER)
        self.assertEqual(a.compare(VersionVector({"a": 2, "b": 1, "c": 1})), BEFORE)
        self.assertEqual(a.compare(VersionVector({"a": 3})), CONCURRENT)
        self.assertEqual(VersionVector().compare(VersionVector({"x": 0})), EQUAL)

    def test_happened_before_through_message_passing(self):
        a, b = VersionVector(), VersionVector()
        a.increment("a")
        sent = a.copy()
        b.merge(sent)
        b.increment("b")
        self.assertTrue(sent < b)
        a.increment("a")  # a's later event is concurrent with b's
        self.assertEqual(a.compare(b), CONCURRENT)

    def test_merge_is_a_lattice_join(self):
        rng = random.Random(2)
        vecs = [VersionVector({r: rng.randrange(4) for r in "abc"}) for _ in range(6)]
        for x, y, z in itertools.permutations(vecs[:3]):
            left = x.copy().merge(y).merge(z)
            right = x.copy().merge(y.copy().merge(z))
            self.assertEqual(left, right)
        for x, y in itertools.combinations(vecs, 2):
            j = x.copy().merge(y)
            self.assertEqual(j, y.copy().merge(x))
            self.assertTrue(x <= j and y <= j)
            self.assertEqual(j.copy().merge(j), j)

    def test_json_round_trip_and_validation(self):
        v = VersionVector({"b": 2, "a": 1})
        self.assertEqual(VersionVector.from_state(json.loads(json.dumps(v.to_state()))), v)
        for bad in ({"a": -1}, {"a": 1.5}, {"a": True}):
            with self.assertRaises(ValueError):
                VersionVector(bad)
        with self.assertRaises(TypeError):
            VersionVector({1: 1})


if __name__ == "__main__":
    unittest.main()
