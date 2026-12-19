"""Randomized convergence fuzzer.

For each trial: create N replicas (3-5) of one CRDT type, then interleave
random local operations with random one-way state transfers (some
in-memory, some round-tripped through the JSON-able state form, i.e. a
simulated network message) and replays of earlier messages (stale,
duplicated and reordered delivery).  Finally run a full anti-entropy pass in a
random order and assert that

1. every replica exposes the identical observable value, and
2. merging all final states into a fresh replica in a *different* random
   order yields that same value (merge order does not matter), and
3. a type-specific semantic oracle holds (counter totals, LWW picks the
   write with the greatest timestamp, RGA keeps exactly the inserted
   characters that were never deleted and places every typed run between
   the neighbours its typist saw, OR-Set holds exactly the elements with
   an add tag that no remove observed).

Run from the command line:  ``python3 -m converge.fuzz --trials 200``
"""

import argparse
import random
import sys
import time

from .gcounter import GCounter, PNCounter
from .lww import LWWRegister
from .mvregister import MVRegister
from .orset import ORSet
from .rga import RGA

ALPHABET = "abcdefghijklmnopqrstuvwxyz "


class ConvergenceError(AssertionError):
    """A trial diverged, broke an oracle, or crashed.

    ``run_fuzz`` fills in ``kind`` and ``seed`` (the exact trial seed) so
    the failure can be replayed with ``--replay KIND:SEED``.
    """

    kind = None
    seed = None


class SimClock:
    """Shared simulated time with a per-replica skew; may freeze or jump back."""

    def __init__(self, world, skew, rng):
        self.world = world
        self.skew = skew
        self.rng = rng

    def __call__(self):
        jitter = -40 if self.rng.random() < 0.05 else 0  # occasional jump back
        return self.world[0] + self.skew + jitter


# ----------------------------------------------------------------------
# per-type adapters: make / op / view / transport / oracle

class _Kind:
    name = ""

    def __init__(self, rng):
        self.rng = rng
        self.log = []

    def transport(self, obj):  # simulate a network hop via serial state
        return obj


class GCounterKind(_Kind):
    name = "gcounter"

    def make(self, rid):
        return GCounter(rid)

    def op(self, obj):
        n = self.rng.randint(1, 5)
        obj.increment(n)
        self.log.append(n)

    def view(self, obj):
        return obj.value

    def transport(self, obj):
        return GCounter.from_state("tmp", obj.to_state())

    def restore(self, obj):
        return GCounter.from_state(obj.replica_id, obj.to_state())

    def oracle(self, value):
        if value != sum(self.log):
            raise ConvergenceError("gcounter %d != total increments %d"
                                   % (value, sum(self.log)))


class PNCounterKind(_Kind):
    name = "pncounter"

    def make(self, rid):
        return PNCounter(rid)

    def op(self, obj):
        n = self.rng.randint(-5, 5)
        obj.increment(n)
        self.log.append(n)

    def view(self, obj):
        return obj.value

    def transport(self, obj):
        return PNCounter.from_state("tmp", obj.to_state())

    def restore(self, obj):
        return PNCounter.from_state(obj.replica_id, obj.to_state())

    def oracle(self, value):
        if value != sum(self.log):
            raise ConvergenceError("pncounter %d != net total %d"
                                   % (value, sum(self.log)))


class LWWKind(_Kind):
    name = "lww"

    def __init__(self, rng):
        super().__init__(rng)
        self.world = [1000]

    def make(self, rid):
        skew = self.rng.randint(-60, 60)
        return LWWRegister(rid, clock=SimClock(self.world, skew, self.rng))

    def op(self, obj):
        value = "%s:%d" % (obj.replica_id, len(self.log))
        ts = obj.set(value)
        self.log.append((ts, value))

    def tick(self):
        self.world[0] += self.rng.randint(0, 3)

    def view(self, obj):
        return (obj.get(), obj.timestamp)

    def transport(self, obj):
        return LWWRegister("tmp", clock=lambda: 0).load_state(obj.to_state())

    def restore(self, obj):
        # a restarted process gets a fresh HLC on the same physical clock
        return LWWRegister(obj.replica_id, clock=obj.hlc.clock).load_state(obj.to_state())

    def oracle(self, value):
        if self.log:
            best = max(self.log)
            if value != (best[1], best[0]):
                raise ConvergenceError("lww kept %r, latest write was %r"
                                       % (value, best))


class MVRegisterKind(_Kind):
    name = "mvregister"

    def make(self, rid):
        return MVRegister(rid)

    def op(self, obj):
        value = "%s:%d" % (obj.replica_id, len(self.log))
        self.log.append((value, obj.set(value)))

    def view(self, obj):
        return tuple(obj.values())

    def transport(self, obj):
        return MVRegister.from_state("tmp", obj.to_state())

    def restore(self, obj):
        return MVRegister.from_state(obj.replica_id, obj.to_state())

    def oracle(self, value):
        # survivors = exactly the writes no other write causally followed
        expected = tuple(sorted((v for v, vv in self.log
                                 if not any(vv < other for _, other in self.log)),
                                key=repr))
        if value != expected:
            raise ConvergenceError("mvregister kept %r, maximal writes are %r"
                                   % (value, expected))


class ORSetKind(_Kind):
    name = "orset"

    def __init__(self, rng):
        super().__init__(rng)
        self.tags = {}         # every add tag ever issued -> element
        self.removed = set()   # every tag some replica observed and removed

    def make(self, rid):
        return ORSet(rid)

    def op(self, obj):
        element = self.rng.choice("uvwxyz")
        if self.rng.random() < 0.55 or element not in obj:
            self.tags[obj.add(element)] = element
        else:
            self.removed |= obj.remove(element)

    def view(self, obj):
        return tuple(obj.elements())

    def transport(self, obj):
        return ORSet.from_state("tmp", obj.to_state())

    def restore(self, obj):
        return ORSet.from_state(obj.replica_id, obj.to_state())

    def oracle(self, value):
        # add-wins: an element is present iff one of its add tags was never
        # observed by a remove
        expected = tuple(sorted({e for tag, e in self.tags.items()
                                 if tag not in self.removed}, key=repr))
        if value != expected:
            raise ConvergenceError("orset converged to %r, add-wins semantics give %r"
                                   % (value, expected))


class RGAKind(_Kind):
    name = "rga"

    def __init__(self, rng):
        super().__init__(rng)
        self.inserted = {}
        self.deleted = set()
        self.placements = []   # (left id, new ids, right id) seen at insert time

    def make(self, rid):
        return RGA(rid)

    def op(self, obj):
        n = len(obj)
        if n and self.rng.random() < 0.3:
            i = self.rng.randrange(n)
            count = min(n - i, self.rng.randint(1, 3))
            self.deleted.update(obj.delete(i, count))
        else:
            text = "".join(self.rng.choice(ALPHABET)
                           for _ in range(self.rng.randint(1, 4)))
            index = self.rng.randint(0, n)
            vis = obj.visible_ids()
            left = vis[index - 1] if index else None
            right = vis[index] if index < n else None
            ids = obj.insert(index, text)
            self.placements.append((left, ids, right))
            for nid, ch in zip(ids, text):
                self.inserted[nid] = ch

    def view(self, obj):
        return obj.text()

    def transport(self, obj):
        return RGA.from_state("tmp", obj.to_state())

    def restore(self, obj):
        return RGA.from_state(obj.replica_id, obj.to_state())

    def oracle(self, value):
        expected = len(self.inserted) - len(self.deleted)
        if len(value) != expected:
            raise ConvergenceError("rga length %d, expected %d" % (len(value), expected))
        if sorted(value) != sorted(ch for nid, ch in self.inserted.items()
                                   if nid not in self.deleted):
            raise ConvergenceError("rga characters differ from surviving inserts")

    def check_replica(self, obj):
        """Intention preservation: every run of typed characters must end
        up between the two characters the typist saw on either side of the
        cursor, however much was inserted concurrently."""
        position = {nid: i for i, nid in enumerate(obj._walk())}
        for left, ids, right in self.placements:
            spots = [position[nid] for nid in ids]
            if spots != sorted(spots):
                raise ConvergenceError("rga run %r was reordered" % (ids,))
            if left is not None and position[left] > spots[0]:
                raise ConvergenceError("rga run %r ended up before its left "
                                       "neighbour %r" % (ids, left))
            if right is not None and position[right] < spots[-1]:
                raise ConvergenceError("rga run %r ended up after its right "
                                       "neighbour %r" % (ids, right))


KINDS = {k.name: k for k in (GCounterKind, PNCounterKind, LWWKind, MVRegisterKind,
                             ORSetKind, RGAKind)}


# ----------------------------------------------------------------------

def run_trial(kind_name, seed, ops=60, replicas=(3, 5), redeliver=0.1, churn=0.05):
    """One trial; returns the converged observable value or raises.

    ``replicas`` is the ``(min, max)`` replica count; each trial picks one
    at random from that range.  ``redeliver`` is the share of steps that
    replay a previously sent snapshot (stale and duplicate delivery).
    ``churn`` is the share of steps where a replica crashes and restarts
    from its persisted state, or leaves (after handing its state to a
    peer) and is replaced by a brand-new replica that bootstraps from
    another peer.
    """
    rng = random.Random(seed)
    kind = KINDS[kind_name](rng)
    n = rng.randint(*replicas)
    rids = ["r%d" % i for i in range(n)]
    reps = [kind.make(rid) for rid in rids]

    sent = []  # every serialized message so far: the network may replay any
    joined = 0
    for _ in range(ops):
        if hasattr(kind, "tick"):
            kind.tick()
        roll = rng.random()
        if roll < churn:
            i = rng.randrange(n)
            if rng.random() < 0.5:
                # crash + restart: in-memory objects are gone; only the
                # durable (serialized) state survives
                reps[i] = kind.restore(reps[i])
            else:
                # graceful leave, then a newcomer joins under a fresh id
                peer = rng.choice([j for j in range(n) if j != i])
                reps[peer].merge(kind.transport(reps[i]))
                joined += 1
                newcomer = kind.make("j%d" % joined)
                newcomer.merge(kind.transport(rng.choice(
                    [reps[j] for j in range(n) if j != i])))
                reps[i] = newcomer
            continue
        roll = rng.random()
        if roll < 0.6:
            kind.op(rng.choice(reps))
        elif roll < 0.6 + redeliver and sent:
            # a delayed, duplicated or reordered message arrives: an old
            # snapshot, possibly already merged, possibly long out of date
            rng.choice(reps).merge(kind.transport(rng.choice(sent)))
        else:
            a, b = rng.sample(range(n), 2)
            src = reps[a]
            if rng.random() < 0.5:
                src = kind.transport(src)
                sent.append(src)
            reps[b].merge(src)

    # anti-entropy: chain everything into one replica, then fan back out
    order = list(range(n))
    rng.shuffle(order)
    for x, y in zip(order, order[1:]):
        reps[y].merge(kind.transport(reps[x]))
    hub = order[-1]
    fan = order[:-1]
    rng.shuffle(fan)
    for x in fan:
        reps[x].merge(kind.transport(reps[hub]))

    views = [kind.view(r) for r in reps]
    if any(v != views[0] for v in views):
        raise ConvergenceError("%s seed %d diverged: %r" % (kind_name, seed, views))

    # merge order independence: fold final states in another order
    fresh = kind.make("fresh")
    other = list(range(n))
    rng.shuffle(other)
    for x in other:
        fresh.merge(kind.transport(reps[x]))
    if kind.view(fresh) != views[0]:
        raise ConvergenceError("%s seed %d: fold order changed result" % (kind_name, seed))

    kind.oracle(views[0])
    if hasattr(kind, "check_replica"):
        kind.check_replica(reps[hub])
    return views[0]


def run_fuzz(kind_name, trials=200, seed=0, ops=60, replicas=(3, 5), redeliver=0.1,
             churn=0.05):
    """Run ``trials`` trials; returns number passed (raises on failure)."""
    for t in range(trials):
        trial_seed = seed * 100003 + t
        try:
            run_trial(kind_name, trial_seed, ops=ops, replicas=replicas,
                      redeliver=redeliver, churn=churn)
        except ConvergenceError as exc:
            exc.kind, exc.seed = kind_name, trial_seed
            raise
        except Exception as exc:
            # a CRDT that raises mid-trial (e.g. on a state it produced
            # itself) is as broken as one that diverges; keep the seed
            err = ConvergenceError("%s seed %d crashed: %s: %s"
                                   % (kind_name, trial_seed, type(exc).__name__, exc))
            err.kind, err.seed = kind_name, trial_seed
            raise err from exc
    return trials


def _count(minimum):
    def parse(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError("expected an integer, got %r" % text)
        if value < minimum:
            raise argparse.ArgumentTypeError("must be at least %d, got %d" % (minimum, value))
        return value
    return parse


def _replica_range(text):
    """``N`` or ``MIN-MAX`` with 2 <= MIN <= MAX."""
    lo, _, hi = text.partition("-")
    try:
        lo = int(lo)
        hi = int(hi) if hi else lo
    except ValueError:
        raise argparse.ArgumentTypeError("expected N or MIN-MAX, got %r" % text)
    if lo < 2 or hi < lo:
        raise argparse.ArgumentTypeError(
            "need 2 <= MIN <= MAX replicas, got %r" % text)
    return lo, hi


def _replay_target(text):
    kind, _, seed = text.partition(":")
    if kind not in KINDS:
        raise argparse.ArgumentTypeError("unknown kind %r (choose from %s)"
                                         % (kind, ", ".join(sorted(KINDS))))
    try:
        return kind, int(seed)
    except ValueError:
        raise argparse.ArgumentTypeError("expected KIND:SEED, got %r" % text)


def _report_failure(exc, args, log_path):
    replay = "python3 -m converge.fuzz --replay %s:%d --ops %d --replicas %d-%d" % (
        exc.kind, exc.seed, args.ops, args.replicas[0], args.replicas[1])
    print("FAILED: %s seed %d: %s" % (exc.kind, exc.seed, exc))
    print("replay: %s" % replay)
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("%s\t%s\t%d\t%s\t%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"),
                                              exc.kind, exc.seed, exc, replay))


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m converge.fuzz",
                                description="CRDT convergence fuzzer")
    p.add_argument("--trials", type=_count(1), default=200)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--ops", type=_count(0), default=60,
                   help="operations and transfers per trial (default 60)")
    p.add_argument("--replicas", type=_replica_range, default=(3, 5),
                   metavar="N|MIN-MAX", help="replicas per trial (default 3-5)")
    p.add_argument("--kind", choices=sorted(KINDS), action="append")
    p.add_argument("--duration", type=float, metavar="SECONDS",
                   help="long-run mode: keep running fresh seed batches until "
                        "this many seconds have passed")
    p.add_argument("--failure-log", metavar="FILE",
                   help="append each failure and its replay command to FILE")
    p.add_argument("--replay", type=_replay_target, metavar="KIND:SEED",
                   help="re-run exactly one trial reported by a failure")
    args = p.parse_args(argv)
    if args.duration is not None and args.duration <= 0:
        p.error("--duration must be positive")
    kinds = args.kind or list(KINDS)
    try:
        if args.replay:
            kind, seed = args.replay
            value = run_trial(kind, seed, ops=args.ops, replicas=args.replicas)
            print("%s seed %d converged to %r" % (kind, seed, value))
            return 0
        if args.duration is not None:
            return _long_run(args, kinds)
        total = time.time()
        for name in kinds:
            start = time.time()
            run_fuzz(name, args.trials, args.seed, args.ops, args.replicas)
            print("%-10s %4d trials converged  (%.2f s)" % (name, args.trials, time.time() - start))
        print("all %d trials passed in %.2f s" % (args.trials * len(kinds), time.time() - total))
        return 0
    except ConvergenceError as exc:
        if exc.kind is None:  # raised by --replay's single trial
            exc.kind, exc.seed = args.replay
        _report_failure(exc, args, args.failure_log)
        return 1


def _long_run(args, kinds):
    """Run batches of ``--trials`` per kind with seeds seed, seed+1, ...
    until ``--duration`` seconds elapse; returns 0 if every trial passed."""
    start = time.time()
    batch = args.seed
    counts = {name: 0 for name in kinds}
    while time.time() - start < args.duration:
        for name in kinds:
            run_fuzz(name, args.trials, batch, args.ops, args.replicas)
            counts[name] += args.trials
        batch += 1
    elapsed = time.time() - start
    for name in kinds:
        print("%-10s %6d trials converged" % (name, counts[name]))
    print("long run: %d trials (seed batches %d..%d) passed in %.1f s"
          % (sum(counts.values()), args.seed, batch - 1, elapsed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
