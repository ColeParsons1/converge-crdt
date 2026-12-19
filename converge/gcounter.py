"""Grow-only and positive-negative counters.

A G-Counter keeps one monotonically increasing slot per replica; the value
is the sum of slots and merge takes the per-slot maximum.  Max is
commutative, associative and idempotent, so any merge order converges.

Replica ids are strings throughout the library so every state is
JSON-serializable.
"""


def _check_amount(amount):
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise TypeError("counter amounts must be int, got %s" % type(amount).__name__)


class GCounter:
    def __init__(self, replica_id, counts=None):
        self.replica_id = replica_id
        counts = dict(counts or {})
        for rid, n in counts.items():
            if not isinstance(rid, str):
                raise TypeError("replica ids must be str, got %r" % (rid,))
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                raise ValueError("slot %r must be a non-negative int, got %r" % (rid, n))
        self.counts = counts

    def increment(self, amount=1):
        _check_amount(amount)
        if amount < 0:
            raise ValueError("a G-Counter can only grow")
        self.counts[self.replica_id] = self.counts.get(self.replica_id, 0) + amount

    @property
    def value(self):
        return sum(self.counts.values())

    def merge(self, other):
        for rid, n in other.counts.items():
            if n > self.counts.get(rid, 0):
                self.counts[rid] = n
        return self

    def to_state(self):
        return {"counts": dict(sorted(self.counts.items()))}

    @classmethod
    def from_state(cls, replica_id, state):
        return cls(replica_id, state["counts"])

    def copy(self):
        return GCounter(self.replica_id, self.counts)

    def __eq__(self, other):
        return isinstance(other, GCounter) and \
            {k: v for k, v in self.counts.items() if v} == \
            {k: v for k, v in other.counts.items() if v}

    def __repr__(self):
        return "GCounter(%r, value=%d)" % (self.replica_id, self.value)


class PNCounter:
    """Counter supporting decrements: a pair of G-Counters (P - N)."""

    def __init__(self, replica_id):
        self.replica_id = replica_id
        self.p = GCounter(replica_id)
        self.n = GCounter(replica_id)

    def increment(self, amount=1):
        _check_amount(amount)
        if amount >= 0:
            self.p.increment(amount)
        else:
            self.n.increment(-amount)

    def decrement(self, amount=1):
        self.increment(-amount)

    @property
    def value(self):
        return self.p.value - self.n.value

    def merge(self, other):
        self.p.merge(other.p)
        self.n.merge(other.n)
        return self

    def to_state(self):
        return {"p": self.p.to_state(), "n": self.n.to_state()}

    @classmethod
    def from_state(cls, replica_id, state):
        c = cls(replica_id)
        c.p = GCounter.from_state(replica_id, state["p"])
        c.n = GCounter.from_state(replica_id, state["n"])
        return c

    def copy(self):
        return PNCounter.from_state(self.replica_id, self.to_state())

    def __eq__(self, other):
        return isinstance(other, PNCounter) and self.p == other.p and self.n == other.n
