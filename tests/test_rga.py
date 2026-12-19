import random
import time
import unittest

from converge.rga import RGA


def clone(doc, rid):
    return RGA.from_state(rid, doc.to_state())


class TestRGALocal(unittest.TestCase):
    def test_insert_delete_text(self):
        d = RGA("a")
        d.append("hello")
        d.insert(0, ">> ")
        d.insert(len(d), "!")
        self.assertEqual(d.text(), ">> hello!")
        d.delete(0, 3)
        self.assertEqual(d.text(), "hello!")
        d.insert(2, "XY")
        self.assertEqual(d.text(), "heXYllo!")
        self.assertEqual(len(d), 8)

    def test_bounds(self):
        d = RGA("a")
        d.append("ab")
        self.assertRaises(IndexError, d.insert, 3, "x")
        self.assertRaises(IndexError, d.delete, 1, 2)

    def test_long_document_has_no_recursion_limit(self):
        d = RGA("a")
        for ch in "x" * 5000:  # 5000-deep chain of origins
            d.append(ch)
        self.assertEqual(len(d.text()), 5000)

    def test_state_round_trip(self):
        d = RGA("a")
        d.append("round trip")
        d.delete(0, 6)
        self.assertEqual(clone(d, "b"), d)
        self.assertEqual(clone(d, "b").text(), "trip")


class TestRGAConcurrent(unittest.TestCase):
    def test_concurrent_inserts_same_position_converge(self):
        base = RGA("a")
        base.append("ac")
        a, b = clone(base, "a"), clone(base, "b")
        a.insert(1, "X")
        b.insert(1, "Y")
        a.merge(clone(b, "b"))
        b.merge(clone(a, "a"))
        self.assertEqual(a.text(), b.text())
        self.assertIn(a.text(), ("aXYc", "aYXc"))

    def test_concurrent_runs_do_not_interleave(self):
        base = RGA("a")
        base.append("[]")
        a, b = clone(base, "a"), clone(base, "b")
        a.insert(1, "alpha")
        b.insert(1, "beta")
        a.merge(b)
        self.assertIn(a.text(), ("[alphabeta]", "[betaalpha]"))

    def test_delete_and_insert_at_same_place(self):
        base = RGA("a")
        base.append("abc")
        a, b = clone(base, "a"), clone(base, "b")
        a.delete(1)           # remove "b"
        b.insert(2, "Z")      # insert after "b"
        a.merge(b)
        b.merge(a)
        self.assertEqual(a.text(), "aZc")
        self.assertEqual(b.text(), "aZc")

    def test_double_delete_is_idempotent(self):
        base = RGA("a")
        base.append("xyz")
        a, b = clone(base, "a"), clone(base, "b")
        a.delete(1)
        b.delete(1)
        a.merge(b)
        self.assertEqual(a.text(), "xz")

    def test_multi_seed_convergence(self):
        for seed in range(25):
            rng = random.Random(seed)
            reps = [RGA("r%d" % i) for i in range(4)]
            for _ in range(80):
                r = rng.choice(reps)
                if len(r) and rng.random() < 0.3:
                    r.delete(rng.randrange(len(r)))
                elif rng.random() < 0.8:
                    r.insert(rng.randint(0, len(r)), rng.choice("abcdef"))
                else:
                    x, y = rng.sample(reps, 2)
                    x.merge(clone(y, y.replica_id))
            # every replica merges every other, each in its own random order
            snapshots = [clone(r, r.replica_id) for r in reps]
            for r in reps:
                others = list(snapshots)
                rng.shuffle(others)
                for o in others:
                    r.merge(o)
            texts = {r.text() for r in reps}
            self.assertEqual(len(texts), 1, "seed %d diverged: %r" % (seed, texts))
            self.assertTrue(all(r == reps[0] for r in reps))


class TestRGAValidation(unittest.TestCase):
    def test_negative_delete_count_rejected(self):
        r = RGA("a")
        r.append("hello")
        with self.assertRaises(ValueError):
            r.delete(0, -1)  # used to delete everything but the last char
        self.assertEqual(r.text(), "hello")
        r.delete(2, 0)
        self.assertEqual(r.text(), "hello")

    def test_bad_argument_types_rejected(self):
        r = RGA("a")
        r.append("hi")
        with self.assertRaises(TypeError):
            r.insert(0, ["x", "yz"])
        with self.assertRaises(TypeError):
            r.insert(1.0, "x")
        with self.assertRaises(TypeError):
            r.delete(1.0)
        with self.assertRaises(TypeError):
            r.delete(True)
        self.assertEqual(r.text(), "hi")

    def test_state_with_dangling_origin_rejected(self):
        r = RGA("a")
        r.append("abc")
        state = r.to_state()
        del state["nodes"][0]  # drop "a": "b" now points at a missing node
        with self.assertRaises(ValueError):
            RGA.from_state("b", state)


class TestRGACachedOrder(unittest.TestCase):
    def test_patched_order_matches_a_fresh_walk(self):
        rng = random.Random(5)
        reps = [RGA("r%d" % i) for i in range(3)]
        for step in range(600):
            r = rng.choice(reps)
            n = len(r)
            if n and rng.random() < 0.3:
                r.delete(rng.randrange(n), 1)
            elif rng.random() < 0.15:
                r.merge(rng.choice(reps))
            else:
                r.insert(rng.randint(0, n), rng.choice(["a", "bc", "def"]))
            fresh = [nid for nid in r._walk() if not r.nodes[nid][2]]
            self.assertEqual(r.visible_ids(), fresh, "step %d" % step)

    def test_visible_ids_returns_a_copy(self):
        r = RGA("a")
        r.append("abc")
        ids = r.visible_ids()
        ids.clear()
        self.assertEqual(r.text(), "abc")

    def test_typing_five_thousand_chars_is_fast(self):
        rng = random.Random(1)
        r = RGA("a")
        start = time.perf_counter()
        for i in range(5000):
            r.insert(rng.randint(0, len(r)), "x")
            if i % 5 == 4:
                r.delete(rng.randrange(len(r)))
        self.assertEqual(len(r), 4000)
        self.assertLess(time.perf_counter() - start, 2.0)  # was ~8 s


class TestRGACursors(unittest.TestCase):
    def test_cursor_follows_its_character_through_remote_edits(self):
        a, b = RGA("a"), RGA("b")
        a.append("hello world")
        b.merge(a)
        cursor = a.id_at(6)                 # on the "w"
        b.insert(0, ">> ")                  # remote edits before the cursor
        b.delete(b.text().index("o"), 1)    # ...and a delete before it
        a.merge(b)
        self.assertEqual(a.text(), ">> hell world")
        self.assertEqual(a.text()[a.index_of(cursor)], "w")

    def test_cursor_on_a_deleted_character_moves_to_the_next_one(self):
        a = RGA("a")
        a.append("abcdef")
        cursor = a.id_at(2)                 # "c"
        a.delete(1, 3)                      # remove "bcd"
        self.assertEqual(a.text(), "aef")
        self.assertEqual(a.index_of(cursor), 1)   # now before "e"
        end = a.id_at(2)
        a.delete(2)
        self.assertEqual(a.index_of(end), 2)      # end of document

    def test_bad_cursor_arguments(self):
        a = RGA("a")
        a.append("x")
        with self.assertRaises(IndexError):
            a.id_at(1)
        with self.assertRaises(KeyError):
            a.index_of((99, "zz"))


if __name__ == "__main__":
    unittest.main()
