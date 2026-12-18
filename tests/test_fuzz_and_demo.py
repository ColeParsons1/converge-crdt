import io
import time
import unittest
from contextlib import redirect_stdout

from converge import demo, fuzz
from converge.lww import LWWRegister
from converge.replica import Replica


class TestFuzz(unittest.TestCase):
    def test_200_trials_per_type_converge(self):
        start = time.time()
        for kind in sorted(fuzz.KINDS):
            with self.subTest(kind=kind):
                self.assertEqual(fuzz.run_fuzz(kind, trials=200, seed=1), 200)
        self.assertLess(time.time() - start, 30.0)

    def test_trial_is_deterministic(self):
        self.assertEqual(fuzz.run_trial("rga", 99), fuzz.run_trial("rga", 99))

    def test_fuzzer_catches_a_broken_merge(self):
        original = LWWRegister.merge

        def naive_merge(self, other):  # "last merged wins" -- not a CRDT
            self.value, self.timestamp = other.value, other.timestamp
            return self

        LWWRegister.merge = naive_merge
        try:
            with self.assertRaises(fuzz.ConvergenceError):
                fuzz.run_fuzz("lww", trials=50, seed=2)
        finally:
            LWWRegister.merge = original


class TestReplicaAndDemo(unittest.TestCase):
    def test_snapshot_transport_converges_all_types(self):
        a, b = Replica("a", clock=lambda: 10), Replica("b", clock=lambda: 20)
        a.doc.append("shared")
        a.tags.add("t")
        a.counter.increment(3)
        b.title.set("B title")
        b.counter.decrement()
        a.receive(b.snapshot())
        b.receive(a.snapshot())
        self.assertEqual(a.view(), b.view())
        self.assertEqual(a.view(), {"counter": 2, "title": "B title",
                                    "tags": ["t"], "doc": "shared"})

    def test_demo_converges(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = demo.main([])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("converged: yes", out)
        self.assertIn("Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.", out)


if __name__ == "__main__":
    unittest.main()
