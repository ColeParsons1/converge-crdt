"""Mutation tests: break each CRDT's merge in a specific way and require
the fuzzer to notice.  A fuzzer that passes broken code proves nothing."""

import unittest
from contextlib import contextmanager

from converge import fuzz
from converge.gcounter import GCounter, PNCounter
from converge.lww import LWWRegister
from converge.mvregister import MVRegister
from converge.orset import ORSet
from converge.rga import RGA


@contextmanager
def patched(cls, name, func):
    original = cls.__dict__[name]
    setattr(cls, name, func)
    try:
        yield
    finally:
        setattr(cls, name, original)


# --- broken merges, one property each ------------------------------------

def gcounter_overwrite(self, other):
    """Not commutative: whoever merges last wins each slot."""
    self.counts.update(other.counts)
    return self


def gcounter_sum(self, other):
    """Not idempotent: re-merging the same state double-counts."""
    for rid, n in other.counts.items():
        self.counts[rid] = self.counts.get(rid, 0) + n
    return self


def pncounter_drop_decrements(self, other):
    """Loses information: decrements never propagate."""
    self.p.merge(other.p)
    return self


def lww_keep_older(self, other):
    """Wrong order: keeps the *smaller* timestamp once both are set."""
    if other.timestamp > (0, 0, "") and (
            self.timestamp == (0, 0, "") or other.timestamp < self.timestamp):
        self.value, self.timestamp = other.value, other.timestamp
    return self


def mvregister_keep_everything(self, other):
    """Never prunes superseded writes."""
    seen = {repr(e) for e in self.entries}
    self.entries += [e for e in other.entries if repr(e) not in seen]
    return self


def orset_ignore_context(self, other):
    """Union of dots, ignoring the causal context: removes never propagate."""
    for element, dots in other.entries.items():
        self.entries.setdefault(element, set()).update(dots)
    for rid, n in other.vv.items():
        self.vv[rid] = max(n, self.vv.get(rid, 0))
    return self


def orset_replace_entries(self, other):
    """Not a union: adopts the other side's dots wholesale."""
    for element, dots in other.entries.items():
        self.entries[element] = set(dots)
    for rid, n in other.vv.items():
        self.vv[rid] = max(n, self.vv.get(rid, 0))
    return self


def rga_ignore_deletes(self, other):
    """Deletes never propagate."""
    for nid in other.nodes:
        if nid not in self.nodes:
            self._merge_chain(other, nid)
    return self


def rga_resurrect(self, other):
    """Un-deletes: the remote flag overwrites the local tombstone."""
    for nid, (origin, char, deleted) in other.nodes.items():
        if nid not in self.nodes:
            self._merge_chain(other, nid)
        elif self.nodes[nid][2] != deleted:
            self.nodes[nid][2] = deleted
            self._cache = None
    return self


def rga_oldest_sibling_first(self):
    """Converges, but walks siblings oldest-first, so a local insert lands
    after earlier text typed at the same spot instead of at the cursor."""
    order = []
    stack = list(reversed(self.children.get((0, ""), ())))
    while stack:
        nid = stack.pop()
        order.append(nid)
        stack.extend(reversed(self.children.get(nid, ())))
    return order


MUTANTS = [
    ("gcounter", GCounter, "merge", gcounter_overwrite),
    ("gcounter", GCounter, "merge", gcounter_sum),
    ("pncounter", PNCounter, "merge", pncounter_drop_decrements),
    ("lww", LWWRegister, "merge", lww_keep_older),
    ("mvregister", MVRegister, "merge", mvregister_keep_everything),
    ("orset", ORSet, "merge", orset_ignore_context),
    ("orset", ORSet, "merge", orset_replace_entries),
    ("rga", RGA, "merge", rga_ignore_deletes),
    ("rga", RGA, "merge", rga_resurrect),
    ("rga", RGA, "_walk", rga_oldest_sibling_first),
]


class TestMutantsAreKilled(unittest.TestCase):
    def test_every_mutant_is_caught(self):
        for kind, cls, name, func in MUTANTS:
            with self.subTest(mutant=func.__name__):
                with patched(cls, name, func):
                    with self.assertRaises(fuzz.ConvergenceError):
                        fuzz.run_fuzz(kind, trials=100, seed=5)

    def test_unmutated_types_still_pass(self):
        for kind in sorted(fuzz.KINDS):
            fuzz.run_fuzz(kind, trials=20, seed=5)


if __name__ == "__main__":
    unittest.main()
