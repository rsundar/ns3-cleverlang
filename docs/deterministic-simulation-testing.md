# Deterministic simulation testing for a distributed event runtime

See the [implementation checklist](../distributed/README.md) for current status, tests and limits.

**Design proposal against [ff68b24](https://github.com/rsundar/ns3-cleverlang/tree/ff68b2439e47e3ee22494a95d201af615b692274).** Build the test environment before committing to a transport or a cluster scheduler.

For a finite, closed workload, moving a simulated node between machines must preserve its observable event history. A slow link between machines may increase execution time. It must never add nanoseconds to the simulated link, change who wins a queue, or silently lose a simulated packet. A run may also terminate with an explicit failure under the failure policy below. Only a complete run that matches the serial result can publish success.

## What to take from TigerBeetle

I reviewed [TigerBeetle d5d023a](https://github.com/tigerbeetle/tigerbeetle/tree/d5d023ae2604145ce32c869dcae6915f3bbe32ec). The useful pieces are separable.

| Source | Mechanism | Application here |
|---|---|---|
| [VOPR guide][vopr-doc] and [cluster implementation][tb-cluster] | Run production logic with controllable time, communication and storage. Interleave ready operations before advancing clocks. | Give the production worker a nonblocking step. Run many workers in one process under virtual time. Add storage only with checkpointing. |
| [VOPR runner][vopr] and [packet simulator][packet] | A seed selects parameters as well as individual decisions. Paths have capacity, delay, filters, replay and asymmetric failures. | Generate both adversarial schedules and named scenarios. Give each directed transport link its own queue and fault policy. |
| [State checker][state] and [protocol-aware testing][aware] | Check intermediate transitions and per-replica progress against shared history. | Catch the first unsafe grant, duplicate admission or wrong dispatch, even if the last checksum happens to match. |
| [Liveness mode][live] and [pending work checks][pending] | Create difficult states under faults, then establish explicit recovery conditions and inspect what remains blocked. | Heal every required partition owner and channel. A majority cannot replace a worker that uniquely owns simulated nodes. |
| [Replica tests][scenarios], [bounded generator][exhaust] and [Vortex][vortex] | Handwritten scenarios, small exhaustive inputs and separate real-process tests complement seeded simulation. | Use CleverLang exploration, seeded runs, forced pthread schedules and finally real multi-process tests. Exact schedule replay applies to the deterministic harness. |

TigerBeetle replicates state. We partition it. Two workers may legitimately have completely different heaps and model state. Equality belongs between a logical node and its serial counterpart, regardless of which worker currently hosts it.

## First acceptance case

Two simulated nodes compete for the last slot in a queue at C. Number the two arrivals X = 1 and Y = 2.

| Model tick | Action |
|---:|---|
| 2 | A schedules X for C after 8 ns. |
| 5 | B schedules Y for C after 5 ns. |
| 10 | Both are due. Serial registration puts X first. C accepts X and drops Y if the queue has one free slot and no intervening service. |

Delay the **runtime** message carrying X until after Y arrives. Check that C waits for the complete safe set, delivers X then Y at tick 10, and produces the same queue decision. Repeat with A and C on one worker, with B and C together, and with all three separated. Include a tie between the parents and a zero-delay child at C.

In a temporary probe on ff68b24, the scan reference, optimized engine and native port all produced 12 for the serial callbacks and 21 when handed the destination events in reverse registration order. This tested ordering only. The one-slot queue is the proposed first model. The current local schedulers obey their contract. The distributed adapter must reconstruct the correct registration order **before** local admission.

## Architecture and boundaries

Use three independent roles. A workload defines simulated nodes, finite initial inputs and deterministic handlers. The serial oracle executes it using the [scan-based ledger](../acceptance/reference/engine.clvr). The system under test executes it through production worker transitions. A separate test driver chooses when workers run, messages arrive and faults occur. The oracle and global checker are observers only. They cannot grant time, unblock the worker or supply the correct next event to it.

| Existing code | Proposed integration |
|---|---|
| [Shared event contract](../acceptance/event_model.clvr), [trace generator](../acceptance/trace.clvr), [core](../src/engine.clvr) | Reuse the two-package build. Add exact per-event observations for small cases, including context, emitted children and model output. Retain the existing 100 seeded traces. |
| [Native driver](../runtime/driver.clvr) | The current Tape returns one grant then closes. The pending queue, time and counters live inside ns3Drive. Extract persistent state plus inspection and one committed transition. Keep ns3Drive as the blocking adapter. Reuse the real queue, overflow checks and ns3Decide. |
| [Host](../runtime/port.c) and [public API](../runtime/port.h) | Preserve mutex commitment, callback ownership and local submission semantics. The test host can return blocked, advance a virtual timer or supply input. The real host still uses pthreads. A blocked worker must yield to the harness. |
| [Synchronization suite](../tests/sync/handoff.clvr) and [native verification](../tests/sync/verify.py) | Extend the bounded transition exploration pattern. Keep barriers, watchdogs, ASan, UBSan and TSan for races that a single-thread harness cannot observe. |

**Keep two time domains.** Model time is an integer event tick. Host time drives virtual delivery, pauses, retry deadlines and scheduling. A test step picks a stable enabled action or advances host time to the next deadline. Enforce fairness even when immediately runnable actions continually regenerate. Never sleep or read a physical clock to make a replay decision. Runtime traffic, retries and grants consume no model UIDs. Begin with default simulation mode. Test realtime pacing separately using the existing clock hooks.

**Define a wire value before a socket.** Use a versioned, length-bounded value with run ID, epoch, round, source and destination logical IDs, event identity, absolute target tick, handler ID, context and canonical payload bytes. Encode fixed widths and byte order explicitly. Validate bounds, owner, schema and tick before admission. Payload pointers, callback addresses, binding indices and local EventIds stay local. Resolve handlers from a registry. A retried transfer keeps its identity. A distinct modeled packet gets a new identity. Use a checked namespace larger than the local 32-bit UID for cluster identities.

**Never use the worker mailbox as the wire API.** Default external submissions are relative to the receiver's admission time. Compute the target once from the sender's model tick and modeled delay. The receiver must hold an absolute target until safe admission. A target behind the committed frontier is a safety failure. Local event IDs also reflect admission order, so stage local and remote emissions together before assigning ranks.

## A first synchronization protocol we can falsify

Start with a conservative, synchronous baseline. It is deliberately expensive and supports zero-delay edges. The initial subset has fixed ownership, no shared mutable state across logical nodes, deterministic handlers with bounded fan-out, a closed root list, and no external input after start. Keep cross-owner cancel, migration, global stop, checkpoint/restart and arbitrary C callbacks outside the first distributed contract. Continue testing core-only features in the existing suite.

1. Give roots registration ranks in input order. At a completed round boundary, collect every worker's next tick, including an explicit empty report. Pick the smallest tick T.
2. Freeze all currently pending events at T as a wave. Within each logical node dispatch in increasing registration rank. Independent nodes may run in either host order. A callback mutates only its node. Any effect on another node goes through a new event.
3. Buffer **all** child emissions with their parent's rank and callback-local emission ordinal. Each sender seals the round with the expected transfer identities or sequence ranges per destination. A seal may arrive before data. Acknowledge only a complete set of unique validated records. Idle workers participate.
4. After completion, order children by (parent registration rank, emission ordinal). Assign increasing ranks after all previous registrations, then admit to destination queues in that order. Children at T form the next wave, behind existing peers. Repeat at T until no work remains there. Use checked arithmetic and enforce explicit work limits.
5. Finish only on a consistent closed round with every worker idle, no executing callbacks, no staged or unacknowledged work, and no outstanding input. Reject late traffic from old rounds or runs. Trailing duplicate packets must never resurrect work.

The argument to test by induction is that a serial engine dispatches a frozen wave in rank order. Its new registrations follow parent dispatch order, then callback emission order. No child can precede an existing peer at T. This gives an independent implementation strategy for matching the serial ledger. A temporary Python feasibility experiment used 1,000 generated 100-event forests, eight logical nodes and 1/2/4/8 workers. Ordered waves matched every per-node history in 4,000 runs. Shuffling each emission batch without restoring order changed at least one node’s history in 3,883 runs. This experiment used predetermined children and tested only the proposed ordering rule. Make the state-dependent queue fixture a permanent test first.

The coordinator can assign ranks from a manifest of (parent rank, child count) pairs. For each parent in rank order, allocate a contiguous range and send the base rank to the affected workers. This keeps payloads off the coordinator. Require a report from every worker, including an empty manifest for a worker with no children. A receiver acknowledges staging before a grant to execute the next wave. Abort explicitly if the staging budget cannot hold the wave. Keep control traffic serviceable while a sender is waiting for credits.

The coordinator in this baseline belongs to the system under test. It sees only protocol messages. Use a distinct test-only checker with access to actual in-flight work. Avoid feeding its knowledge into production decisions.

## Safety, progress and failure reporting

Check every transition on small cases. For long runs stream per-node digests and event counts, retain a bounded history, and replay the first divergent interval with full observations. Compare each node's events **in observed order** before merging independent outputs for presentation. Sorting a faulty history could hide an inversion.

| Property | Check | Deliberately broken implementation the suite must catch |
|---|---|---|
| Causality | A grant cannot exclude an earlier possible event or an unresolved equal-tick predecessor. Local time never decreases. | Deliver a seal before its last record and grant early. |
| Registration | For each node compare tick, identity, context, payload, emitted children and model state with its serial history. | Assign equal-tick ranks by arrival or worker ID. |
| Conservation | Track one logical lifecycle per registration across staging, transport, queue, execution and retirement. Count attempts separately. Each accepted native payload with a release function is released exactly once. | Admit a duplicate, forget a staged item or reuse a binding too early. |
| Isolation | A worker processes only its owned nodes in the current run and epoch. | Replay an old grant or accept a stale batch after an abort. |
| Termination | Completion requires a sealed consistent cut. Hold back a final message after every local heap becomes empty. | Declare success on empty heaps or count a duplicate ACK twice. |
| Progress | Under recovery assumptions, every required owner with outstanding obligations must eventually discharge them. | Suppress the last ACK, starve one ready owner or block control traffic behind a full data queue. |

**Fault phase.** Begin with an eventually reliable transport. Delay and reorder batches, stall one direction, vary capacities down to one, pause a worker, delay a seal and fill queues in a cycle. Keep a path for control messages under backpressure. Add duplicate delivery and lost ACKs at the layer that implements deduplication and retry. Inject byte loss below a reliable adapter only once it exists. A modeled link drop is part of the serial workload. An unhandled transport drop must fail the run.

**Progress phase.** Close input, lift pauses, heal required links, stop introducing new faults and schedule ready workers fairly with bounded service and delivery delays. Keep the difficult state, including queued messages. Require convergence to the serial histories and clean shutdown for finite recoverable workloads. Permanent loss of an owner or coordinator requires a bounded explicit abort in the initial design, with no partial success. A timeout cannot authorize a time grant. Recovery from durable state is a later contract.

**Diagnose the stall.** If obligations remain and no action, deadline or scripted recovery is possible, report deadlock with a wait-for graph. If actions continue without model progress, report the last useful transition per owner, missing transfers and blocked credits. Report a step-budget exhaustion separately from a proven cycle. An infinite zero-delay workload needs a model limit, even on one owner. Do not count heartbeats as useful progress. Use wall-clock watchdogs only for hung test processes.

**Bounded search.** Start with two logical owners, one coordinator and at most two data records. Bound each directed data queue to one slot with a separate control lane. Explore message delivery, seal, acknowledgement, grant and dispatch as individual actions. Use the full canonical state for visited-state equality. Check invariants on every edge and inspect cycles with unmet obligations under the stated fairness assumptions. Distinguish unreachable legal states from invalid encodings and report any exploration cutoff. Encode the shortest failing path as a scenario.

**Replay.** Derive separate deterministic streams for workload, placement, scheduling and faults. Key model randomness by logical identity, independent of host placement. Record the source revision or dirty-tree digest, build versions, generator version, seed, resolved options, workload, placement, bounds, fault script and ordered choices with stable IDs. Reject a replay if a recorded choice is disabled. Keep the first expected and actual record, queue heads, grants, in-flight IDs and a reproducible command. Minimize failures by dropping inputs and faults while preserving prerequisites and the same failure. Promote each minimized case to the fixed corpus.

## Delivery order and exit criteria

The [virtual fault campaign guide](../distributed/recovery.md) documents Phase 4 scenarios, proof bounds, artifacts and replay commands.

The [process verification guide](../cluster/README.md) covers Phase 5 loopback tests, exact frame comparison and scaling measurements. The cross-machine campaign is pending.

Proposed paths are relative to the repository root. Keep the implementation in CleverLang, with C for native host integration and Python for builds, artifacts and running independent seeds.

| Stage | Deliverable | Exit criterion |
|---|---|---|
| 1. Serial oracle | `acceptance/dst/` with the one-slot queue, fixed event identities, exact traces and a bounded workload generator. `tests/dst/` runs the scan ledger and optimized engine. | Serial X wins. Swapping X and Y is detected at C. Two fresh processes produce identical model traces. Varying only the host seed leaves the workload unchanged. |
| 2. Production step | Extract the driver transition. Add a deterministic host, replay runner and the same small scenario through the public C port. | Single-worker traces agree on the shared API subset. Existing verification, sanitizers and callback-release checks pass. Re-run [matched benchmarks](../bench/README.md#compare-with-upstream-ns-3) before merging the refactor. |
| 3. Virtual cluster | Implement the wave protocol with a coordinator, two workers, bounded directed links and explicit yield points. Extend to 1/2/4/8 placements. | Exhaustively explore a finite two-worker case with two parents, two children, one delayed batch and one possible duplicate. Specify bounds, enumerate enabled edges and terminal states, and retain shortest counterexamples. Check all legal placements against the serial trace. |
| 4. Fault campaigns | Seeded faults, recovery, negative controls, per-owner progress and replay artifacts. | Every mutation above fails for the intended reason. Recoverable runs match serial. Unrecoverable cases abort. Replay reproduces the first failure without wall time. |
| 5. Processes and scale | Run the same worker and wire codec over loopback processes, then a real transport on multiple machines. | Per-node histories match across placements. Test disconnect, process loss, shutdown, partial frames and queue pressure. Record actual process traces. A seed alone cannot replay an OS schedule. |

For a first CI budget, run fixed regressions, the smallest bounded graph and a few deterministic seeds via [tests/verify.sh](../tests/verify.sh). Shard larger campaigns by seed across independent processes. Track distinct grant, link, queue and recovery states reached, combinations of faults exercised and shortest witnesses. Report the graph size and exclusions for every bounded claim. Prove local arithmetic, ordering and transition laws with CleverLang where possible. Seed coverage cannot establish universal reachability or freedom from races.

### Scaling beyond the baseline

Use [ns-3's MPI designs][mpi] as comparisons. Its [global implementation][global] checks for messages in flight when advancing time. Its [null-message implementation][null] exchanges time guarantees with neighbors. Benchmark both ideas against the same DST corpus.

First remove per-event coordination by batching. Then try a conservative window with a validated positive minimum cross-worker delay L. From a complete cut at the minimum pending tick T, only process ticks strictly below T + L. Hold the boundary for late ties. Check overflow and keep the original wave protocol for zero lookahead or co-locate zero-delay dependencies. Preserve serial tie order for **both** local and remote future emissions when batching. Windowing needs a new equivalence argument and differential tests before adoption. Evaluate neighbor guarantees after that, especially on sparse topologies. Keep global ranks and full-history checks out of the target hot path once an equivalent distributed ordering scheme is validated.

Run chains, rings, fan-in, fan-out, sparse grids, skewed hot nodes and dense traffic. Compare fixed total work and fixed work per worker separately. Record events/s, speedup over one worker running the same workload, worker utilization, synchronization wait, bytes per remote event, peak memory per worker and the slowest worker. Report the remote fraction, lookahead and topology with every result. Distributing independent test seeds scales test throughput. Accelerating one simulation requires separate evidence.

[vopr-doc]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/docs/internals/vopr.md
[tb-cluster]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/cluster.zig#L526-L601
[vopr]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vopr.zig#L271-L383
[packet]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/packet_simulator.zig
[state]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/cluster/state_checker.zig#L168-L324
[aware]: https://tigerbeetle.com/blog/2026-08-20-protocol-aware-dst/
[live]: https://tigerbeetle.com/blog/2023-07-06-simulation-testing-for-liveness/
[pending]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vopr.zig#L792-L928
[scenarios]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vsr/replica_test.zig#L391-L478
[exhaust]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/testing/exhaustigen.zig
[vortex]: https://github.com/tigerbeetle/tigerbeetle/blob/d5d023ae2604145ce32c869dcae6915f3bbe32ec/src/vortex.zig#L1-L37
[mpi]: https://www.nsnam.org/docs/models/html/distributed.html
[global]: https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/mpi/model/distributed-simulator-impl.cc#L350-443
[null]: https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/mpi/model/null-message-simulator-impl.cc#L291-355
