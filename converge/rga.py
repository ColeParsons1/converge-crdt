"""Replicated Growable Array (RGA) for collaborative plain text.

Every character ever inserted is a node with a unique id
``(lamport_counter, replica_id)`` and a pointer to the node it was
inserted after (its *origin*; ``ROOT`` for the start of the document).
Deletion only sets a tombstone flag, so ids stay addressable forever.

The visible document is a pre-order walk of the origin tree in which the
children of a node are visited in **descending id order**.  A local insert
always gets a counter larger than every id the replica has seen, so it is
visited before any older sibling -- i.e. it appears directly after its
origin, which is exactly where the user typed it.  Concurrent inserts at
the same spot are ordered by id on every replica, so everyone agrees.

This module uses the state-based form: a replica's state is the map
``id -> [origin, char, deleted]`` and ``merge`` is a union of nodes with
tombstones OR-ed together.  Union and OR are commutative, associative and
idempotent, so replicas converge regardless of merge order, and a node's
origin always travels with it (a state contains every node it references).
"""

ROOT = (0, "")


def _check_int(name, value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("%s must be int, got %s" % (name, type(value).__name__))


class RGA:
    def __init__(self, replica_id):
        self.replica_id = replica_id
        self.nodes = {}       # id -> [origin_id, char, deleted]
        self.children = {ROOT: []}
        self.clock = 0
        self._cache = None    # visible id list, invalidated on change

    # ------------------------------------------------------------------
    # reading

    def _walk(self):
        """All node ids in document order (tombstones included)."""
        order = []
        stack = list(self.children.get(ROOT, ()))  # ascending -> pop gives max
        while stack:
            nid = stack.pop()
            order.append(nid)
            kids = self.children.get(nid)
            if kids:
                stack.extend(kids)
        return order

    def _visible(self):
        """The cached visible id list (internal; callers must not mutate)."""
        if self._cache is None:
            self._cache = [nid for nid in self._walk() if not self.nodes[nid][2]]
        return self._cache

    def visible_ids(self):
        """Ids of the visible characters in document order (a copy)."""
        return list(self._visible())

    def text(self):
        nodes = self.nodes
        return "".join(nodes[nid][1] for nid in self._visible())

    def __len__(self):
        return len(self._visible())

    def __str__(self):
        return self.text()

    # ------------------------------------------------------------------
    # stable cursors

    def id_at(self, index):
        """Id of the visible character at ``index``: a cursor anchor that
        keeps pointing at the same character through any later edits."""
        _check_int("index", index)
        vis = self._visible()
        if not 0 <= index < len(vis):
            raise IndexError("index %d out of range 0..%d" % (index, len(vis) - 1))
        return vis[index]

    def index_of(self, nid):
        """Current visible index of the character ``nid``.

        If that character has since been deleted (here or remotely), the
        index of the first visible character after it is returned, which
        is where a cursor parked on it should now sit.
        """
        nid = tuple(nid)
        if nid not in self.nodes:
            raise KeyError("unknown character id %r" % (nid,))
        visible = 0
        for walked in self._walk():
            if walked == nid:
                return visible
            if not self.nodes[walked][2]:
                visible += 1
        raise AssertionError("node missing from walk")  # pragma: no cover

    # ------------------------------------------------------------------
    # local edits

    def _attach(self, nid, origin, char, deleted):
        self.nodes[nid] = [origin, char, deleted]
        kids = self.children.setdefault(origin, [])
        # keep siblings sorted ascending; most inserts land at the end
        if not kids or kids[-1] < nid:
            kids.append(nid)
        else:
            lo, hi = 0, len(kids)
            while lo < hi:
                mid = (lo + hi) // 2
                if kids[mid] < nid:
                    lo = mid + 1
                else:
                    hi = mid
            kids.insert(lo, nid)
        self.children.setdefault(nid, [])
        if nid[0] > self.clock:
            self.clock = nid[0]
        self._cache = None

    def insert(self, index, chars):
        """Insert ``chars`` so the first one lands at visible ``index``.

        Returns the list of new node ids.
        """
        _check_int("index", index)
        if not isinstance(chars, str):
            raise TypeError("chars must be str, got %s" % type(chars).__name__)
        vis = self._visible()
        if not 0 <= index <= len(vis):
            raise IndexError("insert position %d out of range 0..%d"
                             % (index, len(vis)))
        origin = vis[index - 1] if index > 0 else ROOT
        new_ids = []
        for ch in chars:
            self.clock += 1
            nid = (self.clock, self.replica_id)
            self._attach(nid, origin, ch, False)
            new_ids.append(nid)
            origin = nid
        # A local insert has the largest id this replica has seen, so it is
        # its origin's first child in the walk: it lands exactly at visible
        # ``index``.  Patch the cached order instead of re-walking the tree.
        vis[index:index] = new_ids
        self._cache = vis
        return new_ids

    def append(self, chars):
        return self.insert(len(self), chars)

    def delete(self, index, count=1):
        """Tombstone ``count`` visible characters starting at ``index``."""
        _check_int("index", index)
        _check_int("count", count)
        if count < 0:
            raise ValueError("count must be >= 0, got %d" % count)
        vis = self._visible()
        if index < 0 or index + count > len(vis):
            raise IndexError("delete range %d..%d out of bounds 0..%d"
                             % (index, index + count, len(vis)))
        doomed = vis[index:index + count]
        for nid in doomed:
            self.nodes[nid][2] = True
        del vis[index:index + count]  # cached order stays valid
        self._cache = vis
        return doomed

    # ------------------------------------------------------------------
    # replication

    def merge(self, other):
        for nid, (origin, char, deleted) in other.nodes.items():
            mine = self.nodes.get(nid)
            if mine is None:
                # parents first: an origin may be new to us as well
                self._merge_chain(other, nid)
            elif deleted and not mine[2]:
                mine[2] = True
                self._cache = None
        if other.clock > self.clock:
            self.clock = other.clock
        return self

    def _merge_chain(self, other, nid):
        chain = []
        cur = nid
        while cur != ROOT and cur not in self.nodes:
            chain.append(cur)
            cur = other.nodes[cur][0]
        for cid in reversed(chain):
            origin, char, deleted = other.nodes[cid]
            self._attach(cid, origin, char, deleted)

    def to_state(self):
        return {"nodes": [[list(nid), list(o), c, d]
                          for nid, (o, c, d) in sorted(self.nodes.items())]}

    @classmethod
    def from_state(cls, replica_id, state):
        r = cls(replica_id)
        pending = {tuple(nid): (tuple(o), c, d) for nid, o, c, d in state["nodes"]}
        for nid in sorted(pending):  # an origin always has a smaller counter
            o, c, d = pending[nid]
            if o != ROOT and (o not in pending or o >= nid):
                # the node would hang off a missing (or later) origin and
                # silently vanish from the document
                raise ValueError("RGA state: node %r has unknown origin %r" % (nid, o))
            if not isinstance(c, str) or not isinstance(d, bool):
                raise ValueError("RGA state: malformed node %r" % (nid,))
            r._attach(nid, o, c, d)
        return r

    def __eq__(self, other):
        return isinstance(other, RGA) and self.nodes == other.nodes

    def __repr__(self):
        return "RGA(%r, %r)" % (self.replica_id, self.text())
