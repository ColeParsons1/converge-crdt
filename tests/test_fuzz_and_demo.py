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


class TestFuzzOptions(unittest.TestCase):
    def test_replica_range_is_respected(self):
        seen = set()
        original = fuzz.GCounterKind.make

        def spy(kind, rid):
            seen.add(rid)
            return original(kind, rid)

        fuzz.GCounterKind.make = spy
        try:
            fuzz.run_fuzz("gcounter", trials=20, seed=4, replicas=(7, 7))
        finally:
            fuzz.GCounterKind.make = original
        original_ids = {rid for rid in seen if not rid.startswith("j")}  # j* = joiners
        self.assertEqual(original_ids, {"r%d" % i for i in range(7)} | {"fresh"})

    def test_large_trials_converge_for_every_type(self):
        for kind in sorted(fuzz.KINDS):
            with self.subTest(kind=kind):
                fuzz.run_fuzz(kind, trials=3, seed=8, ops=400, replicas=(6, 8))

    def test_replayed_stale_messages_are_harmless(self):
        # half of all steps replay an old snapshot
        for kind in sorted(fuzz.KINDS):
            with self.subTest(kind=kind):
                fuzz.run_fuzz(kind, trials=30, seed=6, redeliver=0.3)

    def test_replay_catches_a_non_idempotent_merge(self):
        from converge.gcounter import GCounter
        original = GCounter.merge

        def additive_merge(self, other):  # sums slots: double-counts replays
            for rid, n in other.counts.items():
                self.counts[rid] = self.counts.get(rid, 0) + n
            return self

        GCounter.merge = additive_merge
        try:
            with self.assertRaises(fuzz.ConvergenceError):
                fuzz.run_fuzz("gcounter", trials=20, seed=2)
        finally:
            GCounter.merge = original

    def test_heavy_churn_converges_for_every_type(self):
        for kind in sorted(fuzz.KINDS):
            with self.subTest(kind=kind):
                fuzz.run_fuzz(kind, trials=30, seed=12, churn=0.2)

    def test_churn_catches_a_restart_that_forgets_the_clock(self):
        from converge.rga import RGA
        original = RGA.from_state.__func__

        def amnesiac(cls, replica_id, state):
            r = original(cls, replica_id, state)
            r.clock = 0  # restarted replica reuses ids it already issued
            return r

        RGA.from_state = classmethod(amnesiac)
        try:
            with self.assertRaises(fuzz.ConvergenceError) as ctx:
                fuzz.run_fuzz("rga", trials=60, seed=3, churn=0.2)
            self.assertIn("seed", str(ctx.exception))
        finally:
            RGA.from_state = classmethod(original)

    def test_cli_rejects_bad_numbers(self):
        import contextlib
        for argv in (["--trials", "0"], ["--ops", "-1"], ["--replicas", "1"],
                     ["--replicas", "5-3"], ["--replicas", "x"]):
            with self.assertRaises(SystemExit) as ctx, \
                    contextlib.redirect_stderr(io.StringIO()):
                fuzz.main(argv)
            self.assertEqual(ctx.exception.code, 2, argv)

    def test_cli_runs_with_replica_range(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fuzz.main(["--trials", "5", "--replicas", "6-8", "--kind", "orset"])
        self.assertEqual(code, 0)
        self.assertIn("orset         5 trials converged", buf.getvalue())


class TestFuzzLongRunAndReplay(unittest.TestCase):
    def test_duration_mode_runs_batches_until_time_is_up(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fuzz.main(["--duration", "0.3", "--trials", "5", "--kind", "gcounter"])
        self.assertEqual(code, 0)
        self.assertIn("long run:", buf.getvalue())

    def test_failure_is_logged_with_a_working_replay_command(self):
        import os
        import tempfile
        original = LWWRegister.merge

        def naive_merge(self, other):
            self.value, self.timestamp = other.value, other.timestamp
            return self

        log = os.path.join(tempfile.mkdtemp(), "failures.tsv")
        LWWRegister.merge = naive_merge
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = fuzz.main(["--kind", "lww", "--trials", "50", "--seed", "2",
                                  "--failure-log", log])
            self.assertEqual(code, 1)
            out = buf.getvalue()
            self.assertIn("FAILED: lww seed", out)
            replay = out.split("replay: ")[1].split()
            self.assertIn("--replay", replay)
            with open(log) as f:
                self.assertIn("--replay lww:", f.read())
            with redirect_stdout(io.StringIO()):  # the replay fails the same way
                self.assertEqual(fuzz.main(replay[3:]), 1)
        finally:
            LWWRegister.merge = original
        with redirect_stdout(io.StringIO()):  # and passes once the bug is gone
            self.assertEqual(fuzz.main(replay[3:]), 0)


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
        self.assertEqual(a.view(), {"counter": 2, "title": "B title", "status": [],
                                    "tags": ["t"], "doc": "shared"})

    def test_concurrent_status_writes_surface_as_a_conflict(self):
        import json
        a, b = Replica("a", clock=lambda: 10), Replica("b", clock=lambda: 20)
        a.status.set("draft")
        b.status.set("final")
        a.receive(b.snapshot())
        self.assertEqual(a.view()["status"], ["draft", "final"])
        # a snapshot from before the status register existed still loads
        old = json.loads(a.snapshot())
        del old["status"]
        c = Replica("c")
        c.receive(json.dumps(old))
        self.assertEqual(c.view()["status"], [])

    def test_restored_replica_continues_without_reusing_ids(self):
        a = Replica("a", clock=lambda: 5000)
        a.doc.append("abc")
        a.tags.add("x")
        a.tags.remove("x")
        a.counter.increment(4)
        a.title.set("before restart")
        saved = a.snapshot()
        peer = Replica("p", clock=lambda: 0)
        peer.receive(saved)

        back = Replica.restore(saved, clock=lambda: 10)  # clock went backwards
        self.assertEqual(back.id, "a")
        self.assertEqual(back.view(), a.view())
        new_ids = back.doc.append("d")
        self.assertGreater(new_ids[0], max(a.doc.nodes))
        self.assertEqual(back.tags.add("y"), ("a", 2))
        back.counter.increment()
        back.title.set("after restart")

        peer.receive(back.snapshot())
        back.receive(peer.snapshot())
        self.assertEqual(peer.view(), back.view())
        self.assertEqual(peer.view(), {"counter": 5, "title": "after restart",
                                       "status": [], "tags": ["y"], "doc": "abcd"})

    def test_demo_converges(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = demo.main([])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("converged: yes", out)
        self.assertIn("status=['needs edits', 'ready for review']", out)
        self.assertIn("everyone now sees ['in review']", out)
        self.assertIn("Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.", out)


if __name__ == "__main__":
    unittest.main()
