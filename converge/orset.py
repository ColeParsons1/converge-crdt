"""Observed-remove set with add-wins semantics.

Every ``add`` attaches a globally unique tag ``(replica, counter)`` to the
element.  ``remove`` tombstones only the tags this replica has *observed*
for that element.  An element is present while it has at least one live
(non-tombstoned) tag.  Consequently, when one replica removes ``x`` while
another concurrently adds ``x``, the concurrent add's fresh tag was not
observed by the remover, so ``x`` survives the merge: **add wins**.

State = (element -> set of *live* tags, set of tombstoned tags, local
counter).  Logically merge is set union on both (commutative, associative
and idempotent); a tag that is tombstoned is then dropped from
``entries``, since the tombstone alone is enough to keep it dead when a
stale replica sends it again.  Elements with no live tags disappear from
``entries`` altogether, so remove-heavy workloads do not keep two copies
of every dead tag.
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
        self.entries = {}       # element -> set of (replica, counter) tags
        self.tombstones = set()
        self.counter = 0

    def add(self, element):
        _check_element(element)
        self.counter += 1
        tag = (self.replica_id, self.counter)
        self.entries.setdefault(element, set()).add(tag)
        return tag

    def remove(self, element):
        """Remove ``element`` as currently observed; returns tags removed."""
        live = self._live_tags(element)
        self.tombstones |= live
        self.entries.pop(element, None)
        return live

    def _live_tags(self, element):
        return self.entries.get(element, set()) - self.tombstones

    def __contains__(self, element):
        return bool(self._live_tags(element))

    def elements(self):
        return sorted((e for e in self.entries if self._live_tags(e)), key=repr)

    def __len__(self):
        return len(self.elements())

    def merge(self, other):
        self.tombstones |= other.tombstones
        for element, tags in other.entries.items():
            fresh = tags - self.tombstones
            if fresh:
                self.entries.setdefault(element, set()).update(fresh)
        for element in list(self.entries):
            live = self.entries[element] - self.tombstones
            if live:
                self.entries[element] = live
            else:
                del self.entries[element]
        # keep our own counter ahead of any tag we have seen from ourselves
        for tags in list(other.entries.values()) + [other.tombstones]:
            for rid, n in tags:
                if rid == self.replica_id and n > self.counter:
                    self.counter = n
        return self

    def to_state(self):
        return {
            "entries": {repr(e): [e, sorted(list(t) for t in tags)]
                        for e, tags in sorted(self.entries.items(), key=lambda kv: repr(kv[0]))},
            "tombstones": sorted(list(t) for t in self.tombstones),
            "counter": self.counter,
        }

    @classmethod
    def from_state(cls, replica_id, state):
        s = cls(replica_id)
        s.tombstones = {tuple(t) for t in state["tombstones"]}
        for _, (element, tags) in state["entries"].items():
            live = {tuple(t) for t in tags} - s.tombstones
            if live:
                s.entries[_freeze(element)] = live
        # our own tags may survive only as tombstones now, so look there too
        own = [n for tags in list(s.entries.values()) + [s.tombstones]
               for rid, n in tags if rid == replica_id]
        s.counter = max([0, state.get("counter", 0)] + own)
        return s

    def same_contents(self, other):
        return self.elements() == other.elements()

    def __eq__(self, other):
        return isinstance(other, ORSet) and self.entries == other.entries \
            and self.tombstones == other.tombstones

    def __repr__(self):
        return "ORSet(%r)" % (self.elements(),)
