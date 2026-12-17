# Phase 1 • Deterministic event simulation tests

For the four-worker [hierarchy model](hierarchy.clvr) and its runtime replay, see the [synchronization guide](../../distributed/hierarchy.md). Run `python3 -B tests/dst/verify.py --waves` for those checks.

For virtual clocks, nonblocking worker steps and Python replay, see the [Phase 2 guide](../../tests/dst/step/README.md).

Run these commands from the repository root with CleverLang 0.2.3, Python 3 and Clang.

```sh
python3 -B tests/dst/verify.py
python3 -B tests/dst/verify.py --replay fixture 0
python3 -B tests/dst/verify.py --replay grid 36
python3 -B tests/dst/verify.py --replay random 4294967295
```

The first command runs the tests, proves the laws, verifies the proof manifests, runs the graph on the C backend, compares all three implementations twice in fresh processes, runs negative controls and repeats the native corpus under ASan and UBSan. It also runs as part of [the full suite](../../tests/verify.sh). Replay rebuilds all three implementations and prints their agreed trace. Use the same checkout, compiler, profile and seed to reproduce a case. A host schedule is absent from this phase.

## What is compared

The [CleverLang workload](model.clvr) registers all sends in packet order. A send schedules one arrival. Each destination can hold one packet. A full queue drops the arrival. Otherwise the packet occupies the slot until a departure event, even when service takes zero ticks.

| Profile | Inputs | Coverage |
|---|---|---|
| fixture | 0 | X starts at 2 and Y at 5. Both reach C at 10. X is accepted, Y drops, X departs at 10. |
| grid | 0 through 728 | All six independent start, flight and service values for two packets range over 0, 1, 2. Both target the same queue. |
| random | Any unsigned 32-bit seed | 1–32 packets across three queues. A fixed integer mixer derives each packet directly from the seed and its ID. CI uses 0 through 1023 plus the high bit and the maximum seed. |

The scan [reference](../reference/engine.clvr) and [optimized engine](../../src/engine.clvr) run the same CleverLang callback via separate package manifests. The [native adapter](../../tests/dst/native.c) runs a separate callback implementation through the public [pthread port](../../runtime/port.h). A bootstrap callback submits the roots. It is outside the observed workload, so native ranks start at the first root. The adapter records successful submission order because the port keeps its internal UID private. It checks invocation and payload release exactly once for every accepted workload callback.

Each row contains tick, label, registration rank, context, payload, slot before and after, and emitted child tick. Label is three times the packet ID plus phase (send 0, arrival 1, departure 2). A child has the next label, its packet's destination and the same payload. The largest unsigned 64-bit value denotes no child. Slot zero means empty. Other slots hold packet ID plus one. Send rows observe the destination slot for diagnostics only.

The [bridge](bridge.clvr) passes actual native observations to CleverLang. After each run, `validate` reconstructs pending obligations from the input and the already checked prefix. It selects the earliest outstanding absolute tick with the oldest registration, verifies every field in observed order and requires complete retirement and empty slots. It never calls the scheduler's comparator or sorts observations. The runner separately compares the complete text of every trace. For fixture and grid, `refines` also checks the arrival/departure projection against the finite transition system.

The first failure includes the numeric profile (0 fixture, 1 grid, 2 random), seed, zero-based callback index and offending values. Reasons are 1 invalid input, 2 unexpected callback, 3 order or rank, 4 tick, 5 context or payload, 6 occupancy, 7 emission and 8 incomplete history. Negative controls delay X's actual submission, swap two observations, remove or duplicate the tail, and corrupt each of the eight fields separately. A crash or unrelated error fails the negative test.

## Exhaustive scope

The [checker](graph.clvr) follows the explicit-state pattern in TLC's [initialization](https://github.com/tlaplus/tlaplus/blob/master/tlatools/org.lamport.tlatools/src/tlc2/tool/ModelChecker.java) and [successor checks](https://github.com/tlaplus/tlaplus/blob/master/tlatools/org.lamport.tlatools/src/tlc2/tool/Worker.java). It runs in CleverLang. No Java or TLA+ runtime is required.

The two-packet projection erases root sends. Each packet is awaiting delivery, ready, occupying the slot, dropped or departed. Delivery order can vary. The checker explores all six candidate actions at every reachable state with a FIFO and an exact 25-entry visited table per timing class. It checks transitions even into visited states. A separate predicate defines legal prefixes and the table must match it in both directions. A cutoff is a failure.

| Timing class | States | Enabled edges | Terminal states |
|---|---:|---:|---:|
| X first, overlap | 8 | 9 | 1 |
| X first, separate | 10 | 12 | 1 |
| Y first, overlap | 8 | 9 | 1 |
| Y first, separate | 10 | 12 | 1 |
| **Total with class included** | **36** | **42** | **4** |

All 64 remaining class/state combinations violate the independent legal-prefix predicate. Every enabled edge strictly increases the sum of lifecycle indices. This proves termination along maximal paths in this finite, acyclic model. A nonterminal dead end, a non-increasing transition and an incomplete search have distinct verdicts. A future cyclic protocol with retries will need explicit fairness and [temporal cycle checks](https://docs.tlapl.us/codebase%3Aliveness).

Arrival order follows target tick, then parent send order. Two packets overlap if the second arrives before the first departure. On equal ticks they overlap exactly when the second send had executed by the first arrival. In grid 36, the earlier departure was already registered before the later root scheduled its arrival, so both packets get service.

Witness digits 1/2 deliver X/Y, 3/4 process their arrivals and 5/6 finish their service. The explorer retains a shortest path to each state. For the X-first overlap case, 24 bypasses X, 1234 overwrites its busy slot and 135 prematurely releases it. Replay rejects disabled actions and distinguishes incomplete paths. The tests also inject deadlock, a self-loop and disappearing work.

## Evidence and limits

| Kernel laws | Scope |
|---|---|
| [full_graph, interval_order, replay_counterexamples](graph.clvr) | All four projected graphs, overflow-safe interval comparison for ordered 64-bit timestamps, and replay of six injected defects plus valid and invalid paths |
| [exact_fixture, first_mismatch](laws.clvr) | Exact reference trace including zero-delay service, successful validation, and rejection of the first arrival inversion |
| [generator_bounds, stable_identity, grid_coverage](laws.clvr) | All 32-bit random seed counts, label reversibility within bounds and round-trip coverage of every grid index |

The 729 concrete schedules are executed and checked against the projection. The graph proof covers the abstract system. Equivalence of all compiled code, the C host and the abstract checker remains an empirical test. The optimized callback path exceeded CleverLang's 100,000-node proof-term limit. The larger seeded corpus is sampled. The graph does not represent arbitrary pthread interleavings, transport failure, distributed time grants or recovery.

## TigerBeetle source review

Reviewed [TigerBeetle d5d023a](https://github.com/tigerbeetle/tigerbeetle/tree/d5d023ae2604145ce32c869dcae6915f3bbe32ec). Phase 1 establishes a serial correctness baseline. The following gaps matter before claiming comparable distributed coverage.

| Source | Phase 1 coverage | Remaining work |
|---|---|---|
| [State checker][state] tracks commits, provenance of requests, prior acknowledgements and replica convergence | Exact registration, payload, child and occupancy checks for every observed callback | Observe internal grants, per-owner histories and outstanding transfers during execution. The native bridge currently checks a captured history. |
| [Reply sequencing][reply] and [VOPR workload checks][workload] reconcile reordered replies with their originating operation | Reject wrong observed order at a single owner, including equal timestamps | Separate arrival at the transport from commit at the model. Never reorder observations to conceal a bug. |
| [Cluster][cluster] drives real code with simulated clocks and I/O. [Packet simulation][network] injects link-specific faults | Real compiled event driver and public callbacks. The finite model explores both delivery orders | Phase 2 adds worker steps and virtual waits. Distributed transport, backpressure across workers and recovery remain open. |
| [Convergence checks][progress] inspect pending obligations under explicit recovery assumptions | All finite obligations retire. Existing [native race tests](../../tests/sync/verify.py) exercise wait predicates and memory races | Check each required owner after healing. A majority of workers cannot stand in for a missing unique owner. |
| [Storage checking][storage] compares equivalent durable state. [Vortex][vortex] also exercises real processes | Exact model state observations and fresh-process repeatability | Checkpoint equivalence when persistence exists, plus multi-process and cluster tests |

See the [distributed testing design](../../docs/deterministic-simulation-testing.md) for the next stages.

[state]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/cluster/state_checker.zig#L114-L324
[reply]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/reply_sequence.zig
[workload]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vopr.zig#L1349-L1410
[cluster]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/cluster.zig#L526-L601
[network]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/packet_simulator.zig
[progress]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vopr.zig#L792-L928
[storage]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/cluster/storage_checker.zig
[vortex]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vortex.zig
