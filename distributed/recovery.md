# Phase 4 · Faults and recovery in the virtual cluster

The [recovery API](src/recovery.clvr) adds bounded retry to the [wave protocol](README.md) and [manager trees](hierarchy.md). The [CleverLang fault host](../tests/dst/faults/host.clvr) drives delivery and expiry. Python builds and launches batches, saves artifacts and compares traces. The C adapter handles input and output. No host decision reads machine time or calls Python.

## Run and replay

From the repository root with CleverLang, Python 3 and Clang installed, run

```sh
python3 -B tests/dst/verify.py --faults
python3 -B tests/dst/verify.py --faults --fault-seed 1729
python3 -B tests/dst/verify.py --fault-case heal
python3 -B tests/dst/verify.py --fault-case missing-ack --minimize --record /tmp/missing-ack.json
python3 -B tests/dst/verify.py --fault-replay /tmp/missing-ack.json
```

The default DST command includes Phase 4. A named negative case passes when the verifier detects the intended defect. For example, `missing-ack` deliberately disables delivery **and** its timer. In the reduced case the settlement root waits on manager 2, which waits on worker 0, which needs a receipt from worker 1. The host reports deadlock at sweep 42. In contrast, `ack-loss` leaves retries enabled but loses every ACK attempt, resulting in a bounded abort.

## Retry contract

1. Use a fresh run and epoch pair for each restart. Set `s.deferred` before publishing any reports to control manager edges individually. For data or control, issue `sendTransfer` once. Retain one `packetFlight` per outstanding route and kind or one `managerFlight` per pending tree edge. Zero attempts means no eligible message.
2. The channel may discard the wire copy. Keep the sender's original route slot or completed subtree and its timer. Deliver an arriving copy with `acceptFlight`. The original identity and contents are checked before admission. A duplicate packet returns DUPLICATE. A consumed tree edge rejects repeats. Neither can spend another credit.
3. On expiry call `retryFlight` on that same timer. RETRANSMIT reuses the record and advances only the host timestamp and attempt counter. RETRY_WAIT leaves it alone. OBSOLETE retires a stale timer. Four failed attempts including the original abort the run. Opening another timer for the same obligation would reset the budget.
4. Only complete data and manifest delivery enables a receipt. Only every required settlement allows commit. The control slot stays independent of the data slot. Children retain parent rank and emission ordinal. A retry never registers another child, advances model time or grants work.
5. The virtual supervisor aborts permanent silence through `stalled`. After abort the host discards the run and its outstanding state. No partial history qualifies as success. A restarted session must reject traffic and expiry from a prior epoch.

The test policy uses four virtual sweeps per retry interval, a seven-sweep directional partition, a five-sweep worker pause, an eight-sweep manager pause, a 32-sweep silence threshold and a 16,384-sweep campaign budget. These are virtual test bounds. They have no wall-clock units. The default Phase 3 convenience exchange still uses direct reliable delivery. Explicit control of attempts is required for Phase 4.

## Evidence

| Check | What it establishes |
| --- | --- |
| [Acceptance model](../acceptance/dst/recovery.clvr) | Two workers, one zero-delay remote child and one lost reverse receipt. An idle settlement may overlap transfer. The kernel checks 68 reachable cuts, 113 increasing edges, prerequisite invariants and one terminal after child execution. |
| [Runtime graph](../tests/dst/faults/graph.clvr) | Reconstruct each cut from a canonical prefix. Replay each outgoing edge on the production worker, all three trees and the real transfer slots. Probe premature grant, exchange and commit, an early retry, duplicate receipt and stale expiry. |
| [Laws and focused tests](../tests/dst/faults/laws.clvr) | Five bit-vector proofs cover deadline and attempt arithmetic. Tests check a restart at a new epoch, exhaustion, terminal isolation and two opposite full data slots with control still progressing. |
| [Seeded runtime](../tests/dst/faults/runner.clvr) | Run 1,756 workloads at 1, 2, 4 and 8 workers. Compare every callback in observed context order with the independently checked serial trace. Inspect route debts, staging, outstanding work, rank uniqueness and final retirement. |
| [Verifier](../tests/dst/faults/check.py) | Compare native and ASan/UBSan outcomes, counts and ordered trace digests, replay 15 fixed scenarios exactly and reject a deliberately altered tape. |

Each seed leaves the workload intact and varies cyclic placement, visit order and transport choices. The campaign delays and reorders messages between lanes, suppresses attempts, injects duplicate and stale copies, pauses workers and managers, temporarily partitions direction 0 to 1 when present, and limits simultaneous data credits to one through three. Every unpaused owner gets a service opportunity each sweep. A host sweep can execute multiple protocol transitions.

| Campaign seed | Serial matches per build | Retries | Duplicate probes | Blocked data sends |
| --- | ---: | ---: | ---: | ---: |
| 0 | 7,024 | 210,405 | 1,978,008 | 80,100 |
| 1729 | 7,024 | 211,283 | 1,978,008 | 88,215 |

## Failure interpretation

- `owner-loss`, `manager-loss` and `root-loss` model permanent silence and require a timeout abort. `ack-loss` exhausts the attempt budget. `cutoff` tests a one-sweep limit. A budget cutoff gives no evidence of deadlock.
- `early-grant`, `rank-swap`, `duplicate`, `stale` and `false-drain` violate causality, registration order, conservation, isolation and termination respectively.
- `missing-ack` and `control-blocked` strand work without an eligible retry, control action, data credit or pending healing event. `livelock` keeps replaying a duplicate without useful progress. `starve` skips an eligible owner. These are bounded diagnostics under the stated host policy.

A JSON artifact contains the source digest, compiler versions, original and resolved plans, ordered observations, outcome, counters and wait edges. Each row records host sweep, round, model tick, operation and three arguments. Operations 0–7 trace scheduling and callbacks, 9–15 trace transfers, 30–34 report worker progress and dependencies, 40–42 give mismatch details and 50–51 give final counters. Replay regenerates the deterministic schedule and rejects the first differing or missing observation. Reduction greedily tries the two-packet fixtures and deletes fault flags while preserving the failure category. It does not guarantee a globally shortest schedule.

The graph exhausts one finite loss scenario. The campaigns sample larger interleavings. Neither establishes unbounded liveness. Retries use shared virtual state and loss is injected above the wire codec. Physical disconnection, independent processes, crash recovery from persistent storage and multi-host performance remain outside this model.
