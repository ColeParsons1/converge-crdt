"""Last-writer-wins register ordered by a hybrid logical clock (HLC).

HLC (Kulkarni et al., 2014) timestamps are ``(wall, logical, node)``
triples.  ``wall`` tracks the largest physical time seen, ``logical``
breaks ties among events within the same ``wall`` value, and ``node``
makes the order total.  Properties that matter here:

* timestamps issued by one clock strictly increase, even if the physical
  clock stalls or jumps backwards;
* after receiving a remote timestamp, every later local timestamp is
  greater than it (causality is respected across replicas);
* ``wall`` stays close to physical time, so "last writer" means roughly
  "most recent in real time" rather than an arbitrary counter.

The physical clock is injected (``clock=callable``), which lets tests and
the fuzzer simulate skewed or frozen clocks deterministically.
"""

import time


class HybridLogicalClock:
    def __init__(self, node_id, clock=None):
        self.node_id = node_id
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.wall = 0
        self.logical = 0

    def now(self):
        """Timestamp for a local event (or a send)."""
        pt = self.clock()
        if pt > self.wall:
            self.wall, self.logical = pt, 0
        else:
            self.logical += 1
        return (self.wall, self.logical, self.node_id)

    def update(self, remote):
        """Fold in a received timestamp; returns the receive-event timestamp."""
        rwall, rlogical = remote[0], remote[1]
        pt = self.clock()
        if pt > self.wall and pt > rwall:
            self.wall, self.logical = pt, 0
        elif rwall > self.wall:
            self.wall, self.logical = rwall, rlogical + 1
        elif self.wall > rwall:
            self.logical += 1
        else:  # equal walls
            self.logical = max(self.logical, rlogical) + 1
        return (self.wall, self.logical, self.node_id)


class LWWRegister:
    """A single value; concurrent writes resolve to the larger timestamp."""

    def __init__(self, replica_id, clock=None, hlc=None):
        self.replica_id = replica_id
        self.hlc = hlc or HybridLogicalClock(replica_id, clock)
        self.value = None
        self.timestamp = (0, 0, "")

    def set(self, value):
        self.value = value
        self.timestamp = self.hlc.now()
        return self.timestamp

    def get(self):
        return self.value

    def merge(self, other):
        if other.timestamp > (0, 0, ""):
            self.hlc.update(other.timestamp)
        if other.timestamp > self.timestamp:
            self.value = other.value
            self.timestamp = other.timestamp
        return self

    def to_state(self):
        return {"value": self.value, "timestamp": list(self.timestamp)}

    def load_state(self, state):
        """Replace the register's contents with a ``to_state()`` dict.

        The clock is advanced past the loaded timestamp: otherwise a
        replica restarted on a machine whose clock is behind would issue
        writes that sort *before* the value it already holds, and merging
        with any peer would silently revert them.
        """
        self.value = state["value"]
        self.timestamp = tuple(state["timestamp"])
        if self.timestamp > (0, 0, ""):
            self.hlc.update(self.timestamp)
        return self

    def __eq__(self, other):
        return isinstance(other, LWWRegister) and \
            (self.value, self.timestamp) == (other.value, other.timestamp)

    def __repr__(self):
        return "LWWRegister(%r @ %r)" % (self.value, self.timestamp)
