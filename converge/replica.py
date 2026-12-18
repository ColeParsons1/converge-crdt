"""A replica bundling one of each CRDT, with JSON state transport.

``Replica.merge(other)`` merges in-memory; ``snapshot()`` / ``receive()``
round-trip the full state through JSON, which is how the demo and the
fuzzer simulate sending state across a network (no shared objects
between replicas, so aliasing bugs cannot hide convergence failures).
"""

import json

from .gcounter import PNCounter
from .lww import LWWRegister
from .orset import ORSet
from .rga import RGA


class Replica:
    def __init__(self, replica_id, clock=None):
        self.id = replica_id
        self.counter = PNCounter(replica_id)
        self.title = LWWRegister(replica_id, clock=clock)
        self.tags = ORSet(replica_id)
        self.doc = RGA(replica_id)

    # -- merging ---------------------------------------------------------
    def merge(self, other):
        self.counter.merge(other.counter)
        self.title.merge(other.title)
        self.tags.merge(other.tags)
        self.doc.merge(other.doc)
        return self

    def snapshot(self):
        return json.dumps({
            "from": self.id,
            "counter": self.counter.to_state(),
            "title": self.title.to_state(),
            "tags": self.tags.to_state(),
            "doc": self.doc.to_state(),
        }, sort_keys=True)

    def receive(self, payload):
        state = json.loads(payload)
        sender = state["from"]
        other = Replica.__new__(Replica)
        other.id = sender
        other.counter = PNCounter.from_state(sender, state["counter"])
        other.title = LWWRegister(sender).load_state(state["title"])
        other.tags = ORSet.from_state(sender, state["tags"])
        other.doc = RGA.from_state(sender, state["doc"])
        return self.merge(other)

    # -- observation -----------------------------------------------------
    def view(self):
        """Observable value of every CRDT (what convergence compares)."""
        return {
            "counter": self.counter.value,
            "title": self.title.get(),
            "tags": self.tags.elements(),
            "doc": self.doc.text(),
        }

    def __repr__(self):
        return "Replica(%r, %r)" % (self.id, self.view())
