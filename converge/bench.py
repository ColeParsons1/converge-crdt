"""Per-type throughput and state-size benchmark.

For each CRDT type, three replicas take turns applying ``ops`` random
local operations (seeded, so every run does the same work); every 10th
step one replica merges another's JSON-serialized state.  Reported per
type: local operations per second, merges per second (including the JSON
round trip), and the size of the final converged state as JSON.

Run:  ``python3 -m converge.bench``  (``--ops N``, ``--seed S``)
"""

import argparse
import json
import random
import sys
import time

from .gcounter import GCounter, PNCounter
from .lww import LWWRegister
from .mvregister import MVRegister
from .orset import ORSet
from .rga import RGA


def _gcounter_op(obj, rng):
    obj.increment(rng.randint(1, 5))


def _pncounter_op(obj, rng):
    obj.increment(rng.randint(-5, 5))


def _lww_op(obj, rng):
    obj.set("v%d" % rng.randrange(1000))


def _mvregister_op(obj, rng):
    obj.set("v%d" % rng.randrange(1000))


def _orset_op(obj, rng):
    element = "item%02d" % rng.randrange(50)
    if element in obj and rng.random() < 0.4:
        obj.remove(element)
    else:
        obj.add(element)


def _rga_op(obj, rng):
    n = len(obj)
    if n and rng.random() < 0.25:
        obj.delete(rng.randrange(n))
    else:
        obj.insert(rng.randint(0, n), rng.choice("abcdefgh "))


def _lww_make(rid):
    ticks = [0]

    def clock():
        ticks[0] += 1
        return ticks[0]
    return LWWRegister(rid, clock=clock)


TYPES = {
    "gcounter": (GCounter, _gcounter_op, lambda state: GCounter.from_state("tmp", state)),
    "pncounter": (PNCounter, _pncounter_op, lambda state: PNCounter.from_state("tmp", state)),
    "lww": (_lww_make, _lww_op,
            lambda state: LWWRegister("tmp", clock=lambda: 0).load_state(state)),
    "mvregister": (MVRegister, _mvregister_op,
                   lambda state: MVRegister.from_state("tmp", state)),
    "orset": (ORSet, _orset_op, lambda state: ORSet.from_state("tmp", state)),
    "rga": (RGA, _rga_op, lambda state: RGA.from_state("tmp", state)),
}


def bench_type(name, ops=5000, seed=0):
    make, op, decode = TYPES[name]
    rng = random.Random(seed)
    reps = [make("r%d" % i) for i in range(3)]
    op_time = merge_time = 0.0
    merges = 0
    for step in range(ops):
        r = reps[step % 3]
        t = time.perf_counter()
        op(r, rng)
        op_time += time.perf_counter() - t
        if step % 10 == 9:
            src, dst = rng.sample(reps, 2)
            t = time.perf_counter()
            dst.merge(decode(json.loads(json.dumps(src.to_state()))))
            merge_time += time.perf_counter() - t
            merges += 1
    for a in reps:
        for b in reps:
            a.merge(b)
    return {
        "type": name,
        "ops": ops,
        "ops_per_sec": ops / op_time if op_time else float("inf"),
        "merges_per_sec": merges / merge_time if merge_time else float("inf"),
        "state_bytes": len(json.dumps(reps[0].to_state())),
    }


def main(argv=None, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog="python3 -m converge.bench",
                                description="CRDT throughput and state-size benchmark")
    p.add_argument("--ops", type=int, default=5000, help="local operations per type")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--kind", choices=sorted(TYPES), action="append")
    args = p.parse_args(argv)
    if args.ops < 1:
        p.error("--ops must be at least 1")
    out.write("%-10s %12s %12s %12s\n" % ("type", "ops/sec", "merges/sec", "state bytes"))
    for name in args.kind or list(TYPES):
        r = bench_type(name, args.ops, args.seed)
        out.write("%-10s %12.0f %12.0f %12d\n"
                  % (name, r["ops_per_sec"], r["merges_per_sec"], r["state_bytes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
