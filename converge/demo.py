"""Three replicas edit a shared document across simulated network partitions.

Run:  ``python3 -m converge.demo``

Every hop between replicas is a JSON snapshot (``Replica.snapshot()`` ->
``Replica.receive()``), so nothing is shared in memory.  Physical clocks
are simulated with skew so the LWW title shows hybrid-logical-clock
ordering at work.
"""

import sys

from .replica import Replica


class Clock:
    """Simulated wall clock in milliseconds, with a per-replica skew."""

    def __init__(self, world, skew):
        self.world = world
        self.skew = skew

    def __call__(self):
        return self.world[0] + self.skew


def sync(dst, src, log=None):
    dst.receive(src.snapshot())
    if log is not None:
        log.append("%s <- %s" % (dst.id, src.id))


def show(title, replicas):
    print("\n== %s ==" % title)
    for r in replicas:
        v = r.view()
        print("  %s  doc=%r" % (r.id, v["doc"]))
        print("     title=%r  tags=%s  counter=%d  status=%s"
              % (v["title"], v["tags"], v["counter"], v["status"]))


def main(argv=None):
    world = [1_000_000]
    alice = Replica("alice", clock=Clock(world, 0))
    bob = Replica("bob", clock=Clock(world, -250))      # bob's clock runs slow
    carol = Replica("carol", clock=Clock(world, 120))
    everyone = [alice, bob, carol]

    # --- phase 1: shared starting point -------------------------------
    alice.doc.append("The quick brown fox jumps over the lazy dog.")
    alice.title.set("Draft")
    alice.tags.add("animals")
    alice.counter.increment()
    alice.status.set("drafting")
    for r in (bob, carol):
        sync(r, alice)
    show("synced starting point", everyone)

    # --- phase 2: partition {alice} | {bob, carol} ---------------------
    print("\n-- network partition: [alice] | [bob, carol] --")
    world[0] += 1000
    # alice, offline: retitles, swaps "quick" for "sleek", drops a tag
    text = alice.doc.text()
    i = text.index("quick")
    alice.doc.delete(i, len("quick"))
    alice.doc.insert(i, "sleek")
    alice.title.set("Fox story (alice)")
    alice.tags.remove("animals")
    alice.counter.increment()
    alice.status.set("ready for review")

    world[0] += 400
    # bob edits the ending; carol adds a prefix; they gossip with each other
    text = bob.doc.text()
    j = text.index("lazy dog")
    bob.doc.delete(j, len("lazy dog"))
    bob.doc.insert(j, "sleepy cat")
    bob.tags.add("animals")          # concurrent re-add: add-wins vs alice's remove
    bob.tags.add("fable")
    bob.counter.increment(2)
    carol.doc.insert(0, "Once upon a time: ")
    carol.title.set("Fox story (carol)")
    carol.counter.increment()
    carol.status.set("needs edits")
    sync(carol, bob)
    sync(bob, carol)
    world[0] += 300
    alice.doc.append(" The end.")     # more offline work on alice's side

    show("divergent replicas during the partition", everyone)

    # --- phase 3: heal and anti-entropy in an arbitrary order ----------
    print("\n-- partition heals; replicas exchange state --")
    order = []
    sync(alice, carol, order)
    sync(bob, alice, order)
    sync(carol, bob, order)
    sync(alice, carol, order)
    print("  merge order:", ", ".join(order))
    show("after merge", everyone)

    views = [r.view() for r in everyone]
    converged = all(v == views[0] for v in views)
    print("\nconverged: %s" % ("yes" if converged else "NO"))
    print("  - text edits from both sides survive (character-level RGA)")
    print("  - title: last writer by hybrid logical clock wins -> %r"
          % views[0]["title"])
    print("  - tag 'animals' kept: bob's concurrent add beats alice's remove (add-wins OR-Set)")
    print("  - counter sums every increment: %d" % views[0]["counter"])
    print("  - status: concurrent writes kept as a conflict (MV-Register) -> %s"
          % views[0]["status"])
    alice.status.set("in review")     # resolving is just a write that saw both
    for r in (bob, carol):
        sync(r, alice)
    print("  - alice resolves the status; everyone now sees %s" % carol.status.values())
    return 0 if converged else 1


if __name__ == "__main__":
    sys.exit(main())
