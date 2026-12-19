import json
import unittest

from converge.mvregister import MVRegister


class TestMVRegister(unittest.TestCase):
    def test_sequential_writes_overwrite(self):
        a, b = MVRegister("a"), MVRegister("b")
        a.set("one")
        b.merge(a)
        b.set("two")
        a.merge(b)
        self.assertEqual(a.values(), ["two"])
        self.assertEqual(a.get(), "two")
        self.assertFalse(a.in_conflict)

    def test_concurrent_writes_are_both_kept_until_resolved(self):
        a, b = MVRegister("a"), MVRegister("b")
        a.set("left")
        b.set("right")
        a.merge(b)
        b.merge(a)
        self.assertEqual(a.values(), ["left", "right"])
        self.assertTrue(a.in_conflict)
        with self.assertRaises(ValueError):
            a.get()
        a.set("resolved")  # sees both, so supersedes both
        b.merge(a)
        self.assertEqual(b.values(), ["resolved"])

    def test_merge_is_idempotent_and_commutative(self):
        a, b, c = MVRegister("a"), MVRegister("b"), MVRegister("c")
        a.set(1)
        b.set(2)
        c.merge(a)
        c.set(3)
        x = MVRegister("x").merge(a).merge(b).merge(c)
        y = MVRegister("y").merge(c).merge(b).merge(a).merge(c)
        self.assertEqual(x.values(), y.values())
        self.assertEqual(x.values(), [2, 3])

    def test_json_round_trip(self):
        a, b = MVRegister("a"), MVRegister("b")
        a.set({"k": [1, 2]})
        b.set("other")
        a.merge(b)
        c = MVRegister.from_state("c", json.loads(json.dumps(a.to_state())))
        self.assertEqual(c, a)
        self.assertEqual(MVRegister("d").get(), None)


if __name__ == "__main__":
    unittest.main()
