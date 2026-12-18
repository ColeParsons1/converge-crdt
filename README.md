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

## Features implemented

| Module | Type | Semantics |
| --- | --- | --- |
| `converge/gcounter.py` | `GCounter`, `PNCounter` | per-replica slots, merge = element-wise max; PN = pair of G-Counters |
| `converge/lww.py` | `HybridLogicalClock`, `LWWRegister` | `(wall, logical, node)` HLC timestamps — monotonic even when the physical clock stalls or runs backwards, causally after anything received; register keeps the greatest timestamp |
| `converge/orset.py` | `ORSet` | unique add tags + observed-remove tombstones; concurrent add vs. remove → **add wins** |
| `converge/rga.py` | `RGA` | character-level Replicated Growable Array: ids `(lamport, replica)`, origin tree walked newest-sibling-first, tombstone deletes, iterative walk (no recursion limit) |
| `converge/replica.py` | `Replica` | one of each CRDT, with JSON `snapshot()` / `receive()` transport |
| `converge/fuzz.py` | fuzzer | random ops on 3–5 replicas, partial gossip (half through JSON state), randomized anti-entropy, fold-order check, per-type oracles |
| `converge/demo.py` | demo | three replicas editing a shared document across a partition |

Every type exposes `merge(other)`, `to_state()` and a `from_state(...)` /
`load_state(...)` counterpart so state can be shipped as JSON.

## Requirements

- Python 3.9+ (tested on 3.9.6), no third-party packages

## Running the demo

Alice is cut off from Bob and Carol. Both sides edit the text, the title
and the tags; then the network heals and they exchange snapshots in an
arbitrary order:

```
$ python3 -m converge.demo

== synced starting point ==
  alice  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1
  bob  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1
  carol  doc='The quick brown fox jumps over the lazy dog.'
     title='Draft'  tags=['animals']  counter=1

-- network partition: [alice] | [bob, carol] --

== divergent replicas during the partition ==
  alice  doc='The sleek brown fox jumps over the lazy dog. The end.'
     title='Fox story (alice)'  tags=[]  counter=2
  bob  doc='Once upon a time: The quick brown fox jumps over the sleepy cat.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=4
  carol  doc='Once upon a time: The quick brown fox jumps over the sleepy cat.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=4

-- partition heals; replicas exchange state --
  merge order: alice <- carol, bob <- alice, carol <- bob, alice <- carol

== after merge ==
  alice  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5
  bob  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5
  carol  doc='Once upon a time: The sleek brown fox jumps over the sleepy cat. The end.'
     title='Fox story (carol)'  tags=['animals', 'fable']  counter=5

converged: yes
  - text edits from both sides survive (character-level RGA)
  - title: last writer by hybrid logical clock wins -> 'Fox story (carol)'
  - tag 'animals' kept: bob's concurrent add beats alice's remove (add-wins OR-Set)
  - counter sums every increment: 5
```

## Running the fuzzer

```
$ python3 -m converge.fuzz --trials 200 --seed 1
gcounter    200 trials converged  (0.07 s)
pncounter   200 trials converged  (0.10 s)
lww         200 trials converged  (0.10 s)
orset       200 trials converged  (0.22 s)
rga         200 trials converged  (1.01 s)
all 1000 trials passed in 1.50 s
```

Options: `--trials N`, `--seed S`, `--ops K` (operations per trial),
`--kind rga` (repeatable). Oracles checked after convergence: counter
value equals the sum of all increments; the LWW register holds the write
with the greatest HLC timestamp; the RGA text holds exactly the inserted
characters that were never deleted; the OR-Set holds only elements that
were added. A failure raises `ConvergenceError` naming the type and seed.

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

# ship state as JSON between processes
import json
wire = json.dumps(a.to_state())
c = RGA.from_state("c", json.loads(wire))
```

## Tests

```
$ python3 -m unittest discover -s tests -v
...
Ran 33 tests in 9.7s

OK
```

Covered: merge commutativity / associativity / idempotence for counters
and OR-Sets (randomized), all permutations of merge order agreeing; HLC
monotonicity under stalled and backwards clocks, causality after receive,
LWW tie-breaking and causal overwrite despite a slow clock; add-wins and
observed-remove semantics; RGA local editing, 5000-character documents,
concurrent same-position inserts, non-interleaving of concurrent runs,
delete/insert races and 25-seed multi-replica convergence; the fuzzer as
a test (200 trials for each of five types, well under 30 s), fuzzer
determinism, a check that the fuzzer actually catches a broken merge, and
the demo converging.

## Roadmap

- delta-state CRDTs (ship only what changed) and op-based RGA with causal
  delivery buffers
- tombstone garbage collection once all replicas have acknowledged a delete
- JSON document CRDT (nested maps / lists, multi-value registers)
- version vectors and dotted version vectors for causal context
- benchmark suite (ops/sec, state size growth) and long-run fuzz mode
- simulated network transport with reordering and duplication

## License

MIT — see [LICENSE](LICENSE).
