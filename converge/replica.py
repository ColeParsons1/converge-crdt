"""A replica bundling one of each CRDT, with JSON state transport.

``Replica.merge(other)`` merges in-memory; ``snapshot()`` / ``receive()``
round-trip the full state through JSON, which is how the demo and the
fuzzer simulate sending state across a network (no shared objects
between replicas, so aliasing bugs cannot hide convergence failures).
"""

import json

from .gcounter import PNCounter
from .lww import LWWRegister
from .mvregister import MVRegister
from .orset import ORSet
from .rga import RGA


class Replica:
    def __init__(self, replica_id, clock=None):
        self.id = replica_id
        self.counter = PNCounter(replica_id)
        self.title = LWWRegister(replica_id, clock=clock)
        self.tags = ORSet(replica_id)
        self.status = MVRegister(replica_id)
        self.doc = RGA(replica_id)

    # -- merging ---------------------------------------------------------
    def merge(self, other):
        self.counter.merge(other.counter)
        self.title.merge(other.title)
        self.tags.merge(other.tags)
        self.status.merge(other.status)
        self.doc.merge(other.doc)
        return self

    def snapshot(self):
        return json.dumps({
            "from": self.id,
            "counter": self.counter.to_state(),
            "title": self.title.to_state(),
            "tags": self.tags.to_state(),
            "status": self.status.to_state(),
            "doc": self.doc.to_state(),
        }, sort_keys=True)

    @classmethod
    def _decode(cls, payload, replica_id=None, clock=None):
        state = json.loads(payload)
        rid = replica_id if replica_id is not None else state["from"]
        r = cls.__new__(cls)
        r.id = rid
        r.counter = PNCounter.from_state(rid, state["counter"])
        r.title = LWWRegister(rid, clock=clock).load_state(state["title"])
        r.tags = ORSet.from_state(rid, state["tags"])
        # snapshots from before the status register existed have none
        r.status = MVRegister.from_state(rid, state.get("status", {"entries": []}))
        r.doc = RGA.from_state(rid, state["doc"])
        return r

    def receive(self, payload):
        return self.merge(self._decode(payload))

    @classmethod
    def restore(cls, payload, clock=None):
        """Rebuild a replica from its own saved ``snapshot()``.

        Use this after a restart: the replica keeps its id, and every
        counter, OR-Set dot and RGA id it issues afterwards is greater than
        anything in the snapshot, while the HLC is advanced past the saved
        title so new writes win even if the machine's clock went backwards.
        Restoring from an *older* snapshot than the replica last shared is
        unsafe (ids could repeat); use a fresh replica id in that case.
        """
        return cls._decode(payload, clock=clock)

    # -- observation -----------------------------------------------------
    def view(self):
        """Observable value of every CRDT (what convergence compares)."""
        return {
            "counter": self.counter.value,
            "title": self.title.get(),
            "tags": self.tags.elements(),
            "status": self.status.values(),
            "doc": self.doc.text(),
        }

    def __repr__(self):
        return "Replica(%r, %r)" % (self.id, self.view())
