"""Version vectors: per-replica event counters for causal comparison.

A version vector maps replica id -> number of events from that replica a
node has seen.  Comparing two vectors tells whether one history contains
the other (``"before"`` / ``"after"``), whether they are ``"equal"``, or
whether each saw something the other did not (``"concurrent"``) -- the
case a CRDT has to resolve.  Merge is the pointwise maximum, so vectors
are themselves a state-based CRDT.
"""

BEFORE = "before"
AFTER = "after"
EQUAL = "equal"
CONCURRENT = "concurrent"


class VersionVector:
    def __init__(self, counts=None):
        self.counts = {}
        for rid, n in (counts or {}).items():
            if not isinstance(rid, str):
                raise TypeError("replica ids must be str, got %r" % (rid,))
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                raise ValueError("count for %r must be a non-negative int, got %r" % (rid, n))
            if n:
                self.counts[rid] = n

    def get(self, rid):
        return self.counts.get(rid, 0)

    def increment(self, rid):
        """Record one more event from ``rid``; returns its new count."""
        self.counts[rid] = self.get(rid) + 1
        return self.counts[rid]

    def merge(self, other):
        for rid, n in other.counts.items():
            if n > self.get(rid):
                self.counts[rid] = n
        return self

    def copy(self):
        return VersionVector(self.counts)

    def dominates(self, other):
        """True when this vector has seen everything ``other`` has."""
        return all(self.get(rid) >= n for rid, n in other.counts.items())

    def compare(self, other):
        """``"before"``, ``"after"``, ``"equal"`` or ``"concurrent"``."""
        ge = self.dominates(other)
        le = other.dominates(self)
        if ge and le:
            return EQUAL
        if ge:
            return AFTER
        if le:
            return BEFORE
        return CONCURRENT

    def __le__(self, other):
        return other.dominates(self)

    def __lt__(self, other):
        return other.dominates(self) and not self.dominates(other)

    def __eq__(self, other):
        return isinstance(other, VersionVector) and self.counts == other.counts

    def __hash__(self):
        return hash(tuple(sorted(self.counts.items())))

    def to_state(self):
        return dict(sorted(self.counts.items()))

    @classmethod
    def from_state(cls, state):
        return cls(state)

    def __repr__(self):
        return "VersionVector(%r)" % (self.to_state(),)
