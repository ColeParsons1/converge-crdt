# converge-crdt

CRDT library: G-Counter, LWW-Register, OR-Set, and RGA text with convergence fuzz testing.

## Overview

`converge` is a small, dependency-free library of **state-based
conflict-free replicated data types**. Replicas edit independently — while
offline, partitioned, or with skewed clocks — and later exchange state in
any order, any number of times. Because every merge is commutative,
associative and idempotent, all replicas end up identical without
coordination.

The library ships with a randomized fuzzer that throws random operations,
random gossip and random merge orders at every type and checks that the
replicas converge to the same, semantically correct value.

Pure Python 3.9 standard library.

## The hard system: convergence under arbitrary interleavings

The core engine of this project is the **adversarial convergence fuzzer**
(`converge/fuzz.py`). A CRDT merge being commutative on paper is worth
nothing until it survives contact with a network that reorders, delays and
repeats everything — the hard problem is **convergence under arbitrary
interleavings, for every CRDT type**, and the fuzzer is what stands
between "looks right" and "provably right to the standard of exhaustive
randomized testing".

How one trial attacks a type (G-Counter, PN-Counter, LWW-Register,
MV-Register, OR-Set, RGA):

1. create 3–5 replicas with skewed simulated clocks (including freezes
   and backwards jumps),
2. interleave 60 random local operations with random one-way state
   transfers — some direct merges, some round-tripped through the
   JSON-able state form to simulate a network hop — while the "network"
   reorders who hears what and replays earlier messages (10% of steps
   deliver an old, possibly stale or already-merged snapshot), and
   replicas churn (5% of steps: a crash that restarts from serialized
   state, or a graceful leave replaced by a new replica id that
   starts from a peer's state),
3. run a full anti-entropy pass in a random order, then fold all final
   states into a fresh replica in a *different* random order,
4. assert all replicas expose the identical observable value, that the
   fold order does not matter, and that a type-specific semantic oracle
   holds (counter totals sum every increment; LWW keeps the greatest HLC
   timestamp; RGA text is exactly the inserted-but-never-deleted
   characters, each typed run placed between the neighbours its typist
   saw; the OR-Set holds exactly the elements with an add tag that
   no remove observed).

A failure raises `ConvergenceError` naming the type and seed, so any
break is exactly reproducible; an exception thrown by a CRDT mid-trial is
reported the same way.

**Scored by** `python3 -m unittest discover` (the fuzzer runs inside the
suite as `test_200_trials_per_type_converge`, 200 trials per type, fixed
seed) and directly by `python3 -m converge.fuzz`. Measured on this
repository (macOS, Python 3.9):

```
$ python3 -m unittest discover
Ran 77 tests in 4.455s   OK          # includes 1200 fuzz trials

$ python3 -m converge.fuzz --trials 200 --seed 1
gcounter    200 trials converged  (0.09 s)
pncounter   200 trials converged  (0.20 s)
lww         200 trials converged  (0.13 s)
mvregister  200 trials converged  (0.66 s)
orset       200 trials converged  (0.28 s)
rga         200 trials converged  (1.00 s)
all 1200 trials passed in 2.36 s
```

That is roughly 12,000 operations per type per run across 3–5 replicas,
with half the state transfers passing through JSON serialization. To date
the fuzzer has found no convergence bug in the shipped types — the suite
instead proves the fuzzer's teeth with mutation tests
(`tests/test_mutations.py`): nine deliberately broken CRDTs, at least
one per type (non-commutative, non-idempotent, lossy, wrong order,
resurrecting deletes, an RGA that converges but walks siblings
oldest-first), each of which must raise `ConvergenceError`. Writing
them exposed a weak oracle: an OR-Set merge that replaced tags instead of
unioning them converged to the *same wrong set* everywhere and passed,
until the oracle was tightened to exact add-wins membership.

## Features implemented

| Module | Type | Semantics |
| --- | --- | --- |
| `converge/gcounter.py` | `GCounter`, `PNCounter` | per-replica slots, merge = element-wise max; PN = pair of G-Counters |
| `converge/lww.py` | `HybridLogicalClock`, `LWWRegister` | `(wall, logical, node)` HLC timestamps — monotonic even when the physical clock stalls or runs backwards, causally after anything received; register keeps the greatest timestamp |
| `converge/mvregister.py` | `MVRegister` | multi-value register: each write carries a `VersionVector`; merge keeps every write no other write saw, so concurrent writes surface as a conflict (`values()`, `in_conflict`) instead of being dropped; the fuzzer's oracle demands exactly the causally maximal writes |
| `converge/orset.py` | `ORSet` | optimized OR-Set: unique add dots + a version-vector causal context instead of tombstones (a dot the context covers but the entries lack was removed); concurrent add vs. remove → **add wins**; state is O(live dots + replicas) — 3,000 add/remove ops over 20 items: JSON state 49,109 → 964 bytes; states in the older tombstone format still load |
| `converge/rga.py` | `RGA` | character-level Replicated Growable Array: ids `(lamport, replica)`, origin tree walked newest-sibling-first, tombstone deletes, iterative walk (no recursion limit); local inserts/deletes patch a cached visible order instead of re-walking (5,000 typed chars + 1,000 deletes: 8.1 s -> 0.03 s) |
| `converge/vclock.py` | `VersionVector` | per-replica event counts; `compare()` → `before` / `after` / `equal` / `concurrent`; merge = pointwise max |
| `converge/replica.py` | `Replica` | one of each CRDT, with JSON `snapshot()` / `receive()` transport and `Replica.restore(snapshot)` to resume after a restart without reusing ids |
| `converge/fuzz.py` | fuzzer | random ops on 3–5 replicas, partial gossip (half through JSON state), randomized anti-entropy, fold-order check, per-type oracles |
| `converge/bench.py` | benchmark | per-type local ops/sec, merges/sec with JSON transport, converged state size |
| `converge/demo.py` | demo | three replicas editing a shared document across a partition |

Every type exposes `merge(other)`, `to_state()` and a `from_state(...)` /
`load_state(...)` counterpart so state can be shipped as JSON.

## Requirements

- Python 3.9+ (tested on 3.9.6), no third-party packages

## Running the demo

Alice is cut off from Bob and Carol. Both sides edit the text, the title,
the tags and a review status (an MV-Register, so the two concurrent
statuses come back as a visible conflict that Alice then resolves);
then the network heals and they exchange snapshots in an arbitrary
order:

```
$ python3 -m converge.demo

== synced starting point ==
  alice  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1  status=['drafting']
  bob  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1  status=['drafting']
  carol  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1  status=['drafting']

-- network partition: [alice] | [bob, carol] --

== divergent replicas during the partition ==
  alice  doc='The sleek brown fox jumps over the lazy dog. The end.'
     title='Fox story (alice)'  tags=[]  counter=2  status=['ready for review']
  bob  doc='Once upon a time: The quick brown fox jumps over the sleepy cat.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=4  status=['needs edits']
  carol  doc='Once upon a time: The quick brown fox jumps over the sleepy cat.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=4  status=['needs edits']

-- partition heals; replicas exchange state --
  merge order: alice <- carol, bob <- alice, carol <- bob, alice <- carol

== after merge ==
  alice  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5  status=['needs edits', 'ready for review']
  bob  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5  status=['needs edits', 'ready for review']
  carol  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5  status=['needs edits', 'ready for review']

converged: yes
  - text edits from both sides survive (character-level RGA)
  - title: last writer by hybrid logical clock wins -> 'Fox story (carol)'
  - tag 'animals' kept: bob's concurrent add beats alice's remove (add-wins OR-Set)
  - counter sums every increment: 5
  - status: concurrent writes kept as a conflict (MV-Register) -> ['needs edits', 'ready for review']
  - alice resolves the status; everyone now sees ['in review']
```

## Running the fuzzer

```
$ python3 -m converge.fuzz --trials 200 --seed 1
gcounter    200 trials converged  (0.09 s)
pncounter   200 trials converged  (0.20 s)
lww         200 trials converged  (0.13 s)
mvregister  200 trials converged  (0.66 s)
orset       200 trials converged  (0.28 s)
rga         200 trials converged  (1.00 s)
all 1200 trials passed in 2.36 s
```

Options: `--trials N`, `--seed S`, `--ops K` (operations per trial),
`--replicas N` or `--replicas MIN-MAX` (default 3-5), `--kind rga`
(repeatable). Bigger trials, 500 ops across 6-8 replicas:

```
$ python3 -m converge.fuzz --trials 50 --ops 500 --replicas 6-8 --seed 3
gcounter     50 trials converged  (0.10 s)
pncounter    50 trials converged  (0.16 s)
lww          50 trials converged  (0.14 s)
orset        50 trials converged  (1.00 s)
rga          50 trials converged  (6.92 s)
all 250 trials passed in 8.32 s
```
 Oracles checked after convergence: counter
value equals the sum of all increments; the LWW register holds the write
with the greatest HLC timestamp; the RGA text holds exactly the inserted
characters that were never deleted, and every run of typed characters
sits between the two characters its typist saw on either side of the
cursor (intention preservation, checked on the full walk including
tombstones); the OR-Set holds exactly the elements that have an add tag
no remove observed (add-wins). A failure raises `ConvergenceError` naming the type and seed.

Long-run mode keeps running fresh seed batches until a time budget is
spent; any failure prints (and with `--failure-log FILE` appends) a
one-line replay command for exactly that trial:

```
$ python3 -m converge.fuzz --duration 5 --trials 50 --seed 100
gcounter      850 trials converged
pncounter     850 trials converged
lww           850 trials converged
orset         850 trials converged
rga           850 trials converged
long run: 4250 trials (seed batches 100..116) passed in 5.3 s

$ python3 -m converge.fuzz --replay rga:42
rga seed 42 converged to 'oxbvhfbqlmvhavhakzvxzqahtghdhhcbhzgluqvbcussqryfxoximd'
```

On a failure the output looks like `FAILED: lww seed 200006: ...`
followed by `replay: python3 -m converge.fuzz --replay lww:200006 --ops 60
--replicas 3-5`, and the command exits with status 1.

## Benchmark

`python3 -m converge.bench` gives every type the same seeded workload:
three replicas take turns applying 5,000 local operations, and every
10th step one replica merges another's JSON-serialized state. It reports
local ops/sec, merges/sec (including the JSON round trip) and the size of
the converged state:

```
$ python3 -m converge.bench
type            ops/sec   merges/sec  state bytes
gcounter         467149        53162           48
pncounter        381363        31149          110
lww              371315        62125           47
mvregister       148361        26899          157
orset            261488         2113         2305
rga                5661           53       148584
```

(Before the OR-Set switched from tombstones to a causal context the same
run measured 185 orset merges/sec and a 46,993-byte state.)

Options: `--ops N`, `--seed S`, `--kind TYPE` (repeatable).

## Library use

```python
from converge.rga import RGA
from converge.orset import ORSet

a, b = RGA("a"), RGA("b")
a.append("hello")
b.merge(a)                 # b now has "hello"
a.insert(5, " world")      # concurrent edits...
b.insert(0, ">> ")
a.merge(b); b.merge(a)
assert a.text() == b.text() == ">> hello world"

tags_a, tags_b = ORSet("a"), ORSet("b")
tags_a.add("x"); tags_b.merge(tags_a)
tags_a.remove("x"); tags_b.add("x")      # concurrent remove vs add
tags_a.merge(tags_b)
assert "x" in tags_a                      # add wins

# stable cursors: anchor on a character id, not an index
cursor = a.id_at(3)                       # the "h" of "hello"
b.insert(0, "!!")
a.merge(b)
assert a.text()[a.index_of(cursor)] == "h"

# ship state as JSON between processes
import json
wire = json.dumps(a.to_state())
c = RGA.from_state("c", json.loads(wire))
```

## Tests

```
$ python3 -m unittest discover -s tests -v
...
Ran 77 tests in 4.455s

OK
```

Covered: merge commutativity / associativity / idempotence for counters
and OR-Sets (randomized), all permutations of merge order agreeing; HLC
monotonicity under stalled and backwards clocks, causality after receive,
LWW tie-breaking and causal overwrite despite a slow clock; add-wins and
observed-remove semantics; RGA local editing, 5000-character documents,
concurrent same-position inserts, non-interleaving of concurrent runs,
delete/insert races and 25-seed multi-replica convergence; the fuzzer as
a test (200 trials for each of six types, well under 30 s), fuzzer
determinism, mutation tests that the fuzzer kills (one or more broken
variants per type), duplicate/stale delivery and replica churn, long-run
mode with failure log and replay, input validation for every type,
OR-Set causal-context compaction and legacy-state loading, the
MV-Register's conflict semantics, version-vector lattice laws, stable RGA
cursors, replica restore after a restart, the benchmark, and the demo
converging.

## Roadmap

Future work is dominated by making the fuzzer hit harder, not by new
types:

- delta-state CRDTs (ship only what changed) and op-based RGA with causal
  delivery buffers
- tombstone garbage collection once all replicas have acknowledged a delete
- dotted version vectors, so causal contexts survive delta (non-contiguous)
  state shipping

## License

MIT — see [LICENSE](LICENSE).
