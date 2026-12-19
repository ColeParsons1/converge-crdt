"""Observed-remove set with add-wins semantics (optimized, Bieniusa 2012).

Every ``add`` attaches a globally unique *dot* ``(replica, counter)`` to
the element.  ``remove`` drops the dots this replica has *observed* for
that element.  An element is present while it has at least one dot.  When
one replica removes ``x`` while another concurrently adds ``x``, the
concurrent add's fresh dot was not observed by the remover, so ``x``
survives the merge: **add wins**.

Instead of keeping a tombstone per removed dot, each replica keeps a
causal context: a version vector ``vv`` mapping replica id -> highest
counter seen.  Because states are always shipped whole, a replica that
has seen dot ``(r, n)`` has seen every ``(r, k)`` with ``k <= n``.  A dot
that is covered by ``vv`` but absent from ``entries`` was therefore
removed.  Merge keeps a dot if both sides have it, or if one side has it
and the other side's context has not yet seen it.  This is commutative,
associative and idempotent, and the state is O(live dots + replicas)
instead of O(every add ever made).
"""



def _freeze(value):
    """Undo JSON's tuple -> list conversion so elements stay hashable."""
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def _check_element(element):
    """Elements must survive a JSON round trip unchanged."""
    if isinstance(element, tuple):
        for item in element:
            _check_element(item)
    elif not (element is None or isinstance(element, (str, int, float))):
        raise TypeError("ORSet elements must be str, int, float, bool, None or "
                        "tuples of those; got %s" % type(element).__name__)


class ORSet:
    def __init__(self, replica_id):
        self.replica_id = replica_id
        self.entries = {}   # element -> set of live (replica, counter) dots
        self.vv = {}        # replica -> highest counter observed (causal context)

    @property
    def counter(self):
        """This replica's latest add counter."""
        return self.vv.get(self.replica_id, 0)

    def add(self, element):
        _check_element(element)
        n = self.counter + 1
        self.vv[self.replica_id] = n
        dot = (self.replica_id, n)
        self.entries.setdefault(element, set()).add(dot)
        return dot

    def remove(self, element):
        """Remove ``element`` as currently observed; returns dots removed."""
        return self.entries.pop(element, set())

    def __contains__(self, element):
        return element in self.entries

    def elements(self):
        return sorted(self.entries, key=repr)

    def __len__(self):
        return len(self.entries)

    def _seen(self, dot):
        return dot[1] <= self.vv.get(dot[0], 0)

    def merge(self, other):
        merged = {}
        for element in set(self.entries) | set(other.entries):
            mine = self.entries.get(element, set())
            theirs = other.entries.get(element, set())
            keep = mine & theirs
            keep |= {d for d in mine - theirs if not other._seen(d)}
            keep |= {d for d in theirs - mine if not self._seen(d)}
            if keep:
                merged[element] = keep
        self.entries = merged
        for rid, n in other.vv.items():
            if n > self.vv.get(rid, 0):
                self.vv[rid] = n
        return self

    def to_state(self):
        return {
            "entries": {repr(e): [e, sorted(list(t) for t in dots)]
                        for e, dots in sorted(self.entries.items(), key=lambda kv: repr(kv[0]))},
            "vv": dict(sorted(self.vv.items())),
        }

    @classmethod
    def from_state(cls, replica_id, state):
        """Load a ``to_state()`` dict.

        States written before the causal-context format (with explicit
        ``tombstones``) are converted: every dot they mention is covered by
        the rebuilt version vector, and tombstoned dots are dropped.
        """
        s = cls(replica_id)
        dead = {tuple(t) for t in state.get("tombstones", ())}
        seen = list(dead)
        for _, (element, dots) in state["entries"].items():
            dots = {tuple(t) for t in dots}
            seen.extend(dots)
            live = dots - dead
            if live:
                s.entries[_freeze(element)] = live
        if "vv" in state:
            s.vv = {rid: int(n) for rid, n in state["vv"].items()}
        for rid, n in seen:
            if n > s.vv.get(rid, 0):
                s.vv[rid] = n
        return s

    def same_contents(self, other):
        return self.elements() == other.elements()

    def __eq__(self, other):
        return isinstance(other, ORSet) and self.entries == other.entries \
            and self.vv == other.vv

    def __repr__(self):
        return "ORSet(%r)" % (self.elements(),)
