"""Multi-value register: keeps every concurrent write instead of picking one.

Each write is stored with the version vector of the history it was made
in.  A ``set`` supersedes everything the writer has seen (its vector is
the join of all current entries plus one more event of its own); merge
takes the union of both sides' entries and drops any entry whose vector
is strictly dominated by another's.  What remains is exactly the set of
writes no other write knew about -- the conflict, for the application to
resolve (and resolving it is just another ``set``).

Unlike :class:`converge.lww.LWWRegister`, no write is ever silently lost
to clock skew.
"""

from .vclock import VersionVector


class MVRegister:
    def __init__(self, replica_id):
        self.replica_id = replica_id
        self.entries = []   # [(value, VersionVector)], none dominated by another

    def set(self, value):
        """Overwrite every value this replica has seen; returns the new vector."""
        vv = VersionVector()
        for _, other in self.entries:
            vv.merge(other)
        vv.increment(self.replica_id)
        self.entries = [(value, vv)]
        return vv.copy()

    def values(self):
        """Current values (several if writes were concurrent), sorted by repr."""
        return sorted((value for value, _ in self.entries), key=repr)

    def get(self):
        """The single value, or ``None`` when empty; raises on a conflict."""
        vals = self.values()
        if len(vals) > 1:
            raise ValueError("conflicting concurrent values: %r" % (vals,))
        return vals[0] if vals else None

    @property
    def in_conflict(self):
        return len(self.entries) > 1

    def merge(self, other):
        combined = {}
        for value, vv in self.entries + other.entries:
            combined[vv] = value  # equal vectors are the same write
        kept = [(value, vv) for vv, value in combined.items()
                if not any(vv < o for o in combined)]
        kept.sort(key=lambda e: sorted(e[1].counts.items()))
        self.entries = kept
        return self

    def to_state(self):
        return {"entries": [[value, vv.to_state()] for value, vv in self.entries]}

    @classmethod
    def from_state(cls, replica_id, state):
        r = cls(replica_id)
        r.merge(_Raw([(value, VersionVector.from_state(vv))
                      for value, vv in state["entries"]]))
        return r

    def __eq__(self, other):
        return isinstance(other, MVRegister) and \
            sorted(map(repr, self.entries)) == sorted(map(repr, other.entries))

    def __repr__(self):
        return "MVRegister(%r, %r)" % (self.replica_id, self.values())


class _Raw:
    def __init__(self, entries):
        self.entries = entries
