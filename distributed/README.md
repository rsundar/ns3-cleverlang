# Distributed event implementation checklist

Four of the five [planned stages](../docs/deterministic-simulation-testing.md#delivery-order-and-exit-criteria) are complete. Phase 3 runs a closed simulation across virtual workers in one process. Phase 4 adds bounded virtual fault recovery. Phase 5 now runs separate processes over loopback. Cross-machine verification is pending.

## Completed foundations

- [x] **Phase 1.** [Deterministic workload and serial oracle](../acceptance/dst/README.md), independent state checker, one-slot queue and same-tick winner tests.
- [x] **Phase 2.** [Persistent event worker and virtual host](../tests/dst/step/README.md) with separate host and model clocks, replay and native callback ownership checks.
- [x] **Shared infrastructure.** [Actors](../actors/README.md) provide ordered messaging, process monitoring and framed TCP. [Concurrent ingress](../actors/ingress/README.md) handles cooperative producer cancellation. A dedicated actor adapter now carries wave traffic through virtual mailboxes.

## Phase 3 complete within the virtual cluster bounds

- [x] Fixed context ownership and closed root input. Each worker has a separate production [event queue](../runtime/driver.clvr).
- [x] [Reduce queue heads, seals and receipt completion through binary trees](hierarchy.md). Check complete worker coverage for every supported width.
- [x] Wait for one head report per worker, including idle workers. Grant the minimum pending tick. Reject stale round submissions and duplicate reports.
- [x] Freeze the wave. Run due callbacks on their owners. Stage local and remote children in parent registration order, then emission order. Give zero-delay children a later wave at the same tick.
- [x] Require every owner to seal, including idle owners. Apply staged work before reopening reports. Finish only when every head is empty and all registered work has completed.
- [x] Check per-context histories across 1, 2, 4 and 8 virtual workers.
- [x] Transfer each batch over a bounded route with independent control capacity and a versioned event envelope.
- [x] Validate transfers, stage each record once, and acknowledge a complete sequence range. Require every route receipt before committing the wave.
- [x] Replay all enabled edges of the finite two-worker model and retain shortest counterexamples for five protocol defects.
- [x] Run every corpus input through the actor adapter at four worker counts.

## Phase 4 complete within the virtual fault bounds

- [x] [Seeded fault campaigns](recovery.md) cover loss, direction-specific partitions, duplicate traffic, delayed reports, queue pressure and recovery.
- [x] Bound retries and abort permanent loss. Check per-owner progress and distinguish blocked work, duplicate traffic, starvation and budget cutoff.
- [x] Replay the combined two-worker graph and compare recovered callbacks with the serial oracle. Record and reduce failures. Run `python3 -B tests/dst/verify.py --faults`.

## Phase 4E causal dependencies

- [x] [Execute causal event graphs](causality.md) with state-dependent fan-out, joins, repeated contexts and feedback. Compare full histories against the serial oracle.
- [x] Prove abstract finite-run equivalence and progress, exhaust bounded worker schedules and replay fault campaigns. Run `python3 -B tests/dst/verify.py --causal` with Lean 4.34.0.

## Phase 5 processes and scaling

- [x] [Run the causal engine on separate CleverLang processes](../cluster/README.md) with worker-owned event queues, global grants, staged transfers, destination receipts and acknowledged shutdown.
- [x] Check every width from one to eight. Exercise process loss, disconnects, partial frames, stalled writes and invalid receipts. Record and compare frame traces with `--processes --record DIR` and `--process-replay DIR`.
- [x] [Aggregate worker reports in separate CleverLang managers](../cluster/README.md#hierarchical-coordination). Check all bounded reduction states and compare the flat and hierarchical histories.
- [x] [Measure loopback throughput, traffic and memory](../cluster/README.md#loopback-measurements) with `--process-bench`.
- [ ] Run across separate hosts and repeat the placement, failure and scaling campaigns.

Cross-owner event cancellation, worker migration, arbitrary native handlers, positive lookahead and checkpoint recovery are outside the initial closed-workload contract. Cancelling a producer does not cancel a scheduled simulation event.

## Runtime and verification

[The coordinator](src/waves.clvr) only grants a tick after all queues have reported. Registration rank is a ledger index. The local queue sees each worker's subsequence of global registration order. After worker seals, the coordinator waits for a receipt from every nonempty route. A worker with no children still seals. Empty head reports can establish termination only after the preceding exchange has committed. The ledger retains up to 65,536 registrations per run and the staging buffer uses insertion sort. This is a correctness baseline.

```mermaid
flowchart LR
    A[Closed roots] --> B[Reduce queue heads]
    B --> C{Any event?}
    C -->|yes| D[Grant minimum tick]
    D --> E[Run due callbacks and buffer children]
    E --> F[Reduce worker seals]
    F --> M[Deliver records and manifests independently]
    M --> R[Reduce settled sources]
    R --> G[Admit children in registration order]
    G --> B
    C -->|no and ledger complete| H[Drained]
```

### Driving the protocol

1. Create a fixed placement and use `clusterSession` with a nonzero run ID and epoch. Allocate a fresh pair for each restarted session. The convenience `cluster` constructor uses (1, 1) for isolated tests. Register roots, close input, collect every report and call `grantWave`.
2. Each owner calls `dispatchEvent`, zero or more `emitChild` operations, and `finishEvent` until its granted tick is empty. Even same-owner children enter the outbox. All participants call `sealWave`.
3. Use `exchangeWave` for deterministic in-memory delivery, or `exchangeUsing` with [a dedicated actor bus](src/bus.clvr). The bus transports a whole envelope as fourteen numbered words using a one-message mailbox per worker. Remote fragments pass through the actor frame codec, admission and sender retirement. The host pumps one envelope at a time. An adapter error during delivery aborts the run.
4. For controlled interleavings, call `beginTransfers`, then [sendTransfer, peekTransfer and receiveTransfer](src/transfer.clvr) on individual routes. Resolve a route by its source and destination for the current wave. Its numeric buffer index has no meaning outside the wave. Check `commitWave` before requesting the next reports. `grantWave` changes the phase to DRAINED only on a complete empty cut.

A route exists for each nonempty source and destination pair. Its sender retains a bounded immutable outbox. Each route allows one outstanding data record plus one independent control packet. A manifest carries the final sequence N and can overtake data. Ordered records 1 through N and a matching manifest enable a reverse receipt in the vacated control slot. A repeated packet with matching identity and contents is harmless. Rejected packets leave the original slot intact. Admission reorders validated children by parent rank and emission ordinal, including when the sender and receiver are the same worker.

The [wire format](src/envelope.clvr) is exactly 112 bytes. Its little-endian U64 fields are version, kind, run, epoch, round, source, destination, sequence or count, parent rank, ordinal, tick, context, handler label and payload. Context and label must fit U32. Control packets zero the child fields. This virtual transport validates a delivery against the retained packet. Separate processes will need their own transport ownership and failure handling. A missing packet or receipt stalls the barrier until the host resumes delivery. The [Phase 4 host](recovery.md) adds explicit attempt timers to this baseline.

### Verification

Run `python3 -B tests/dst/verify.py --waves` from the repository root. The [CleverLang harness](../tests/dst/waves/check.clvr) executes the workload without consulting the serial trace. It compares each context in the order actually observed. A sender cannot inspect a remote destination's queue, so SEND comparisons omit that diagnostic occupancy. ARRIVE and DEPART compare both queue states, including which packet was dropped. Tick, identity, rank, context, payload and child tick must match for every callback.

| Workload | Placement and visitation order | Runs per build |
|---|---|---:|
| One-slot fixture | Every assignment of A, B and C at four worker counts, forward and reverse | 1,170 |
| 729 timing combinations | Same placement matrix | 852,930 |
| 1,026 generated inputs | One cyclic placement per worker count, forward and reverse | 8,208 |
| **Direct delivery total** | **1,756 workloads** | **862,308** |
| Actor delivery | Each input at each worker count with one placement and visitation order | 7,024 |

The [hierarchical synchronization checks](hierarchy.md#evidence-and-bounds) add 13 kernel laws, 21,663 tree replays and 510 worker subsets per build.

[Six focused tests and thirteen kernel laws](../tests/dst/waves/laws.clvr) cover barriers, rank decisions, sequence arithmetic, identity checks, wire boundaries and checker sensitivity. The kernel proves the scalar laws. The native and ASan/UBSan builds exercise the mutable protocol, placement matrix and graph.

### Exhaustive transfer graph

[graph.clvr](../tests/dst/waves/graph.clvr) enumerates **673 states, 1,842 edges and two drained terminals**. Two workers each dispatch one tick-10 parent, both emitting one zero-delay child to worker 1. A record or control packet may remain pending while other actions proceed. Either route can retain one duplicate of any delivered packet, with at most one duplicate in the run. It may be delivered after the next round or after termination. The two terminal states distinguish no duplicate from a spent duplicate.

The independent specification uses a completion bit per action and the retained packet identity. Together these determine the full logical state for the fixed workload. Route indices are normalized by source. Breadth-first search compares exact keys, requires a strictly increasing key on every edge, fails on storage exhaustion and replays each shortest prefix plus outgoing transition against the native implementation. Every reached destination is checked against queue counts, active callbacks, registration order, slots, seals, receipts, reports, phase and clock. The two-worker result does not cover unbounded networks, independent process crashes or arbitrary callback programs.

[Five counterexamples](../tests/dst/waves/counterexamples.json) record the shortest failing action sequences. The verifier requires the same failures in both builds. Action IDs are stable within this model.

| IDs | Action |
|---|---|
| 0–2 | Initial reports, then grant |
| 3–10 | Parent dispatch, emission, completion and seal, one pair per operation |
| 11 | Begin transfer |
| 12–23 | Data, manifest and receipt. Each group of four sends on route 0 or 1, then delivers on route 0 or 1. |
| 24–27 | Commit, two reports and next grant |
| 28–31 | Dispatch and finish each child in order |
| 32–38 | Two seals, empty exchange, commit, two reports and termination |
| 39 | Deliver the retained duplicate |
| 40–45 | Deliver and retain a copy of action 14, 15, 18, 19, 22 or 23 respectively |
