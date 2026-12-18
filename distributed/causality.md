# Phase 4E · Causal event graphs

The [CleverLang interpreter](../causal/src/program.clvr) drives the existing virtual worker queues, reduction tree and receipt protocol. A callback can change which events exist, their values and their times. The [serial oracle](../acceptance/causal/oracle.clvr) runs the same input with a separate scheduler and rule evaluator.

Run the complete Phase 4E check from the repository root with CleverLang, Clang and Lean 4.34.0 installed.

```sh
python3 -B tests/dst/verify.py --causal
# When lean is outside PATH
LEAN=/path/to/bin/lean python3 -B tests/dst/verify.py --causal
```

The dedicated command requires Lean. The full DST command runs the native checks and CleverLang proofs and reports a skipped induction if Lean is unavailable. The [toolchain file](../acceptance/causal/lean-toolchain) pins Lean for elan. The proof uses only Std. Python checks proof results and native run totals. All graph generation, scheduling, recovery and comparisons execute in CleverLang.

## The model

A program has initial values indexed by context, an ordered list of roots, rules indexed by label and ordered edges. A rule may run repeatedly. Each execution gets its own registration rank. Immutable placement maps exactly one worker to each context. A context owns one cell shared by all its rules.

1. A root carries a tick, rule label and payload. Register roots in declaration order, including when their ticks are out of order.
2. A callback computes `new = prior * scale + payload + bias` modulo 2^64 and increments the context visit count.
3. Enabled outgoing edges emit children in declaration order. The child payload is the new value plus an offset modulo 2^64. Guards use the new value, its parity or the updated visit count. An edge may also fire unconditionally.
4. A child receives the parent tick plus a nonnegative delay, checked against 2^63 − 1. Zero-delay children wait for the next wave at the same tick.
5. At the barrier, [stageTransfers](src/transfer.clvr) lets the interpreter check parent ranks and ordinals before commit. Every route needs a receipt. Admitting the sorted batch assigns the same ranks as immediate serial insertion.

For example, this feedback program emits two additional callbacks at tick 5. Each callback reads the cell updated by its predecessor. The cell ends at 7 after values 1, 3 and 7.

```cleverlang
var p = program()
p.initial.push(0u64)
p.rules.push(Rule(0u32,1u64,1u64))
p.roots.push(Root(5u64,0u32,0u64))
p.edges.push(Edge(0u32,0u32,0u64,0u64,BEFORE_VISIT,3u64))
var owners = Buf<U64>()
owners.push(0u64)
val h = runProgram(p,owners,1u64,3u64,false)
```

The [generators](../acceptance/causal/generate.clvr) include a feedback loop spanning A, B and C. A competing root writes B before A's first child arrives. Two laps finish with A = 35, B = 23 and C = 34. The diamond has two paths into one context. Only the second arrival emits the accumulated result. That guard counts visits, so distinct-source joins require a model that tracks source identity.

## What the checker observes

The rule graph can contain cycles. The realized dependencies between event occurrences form a DAG. Two relations strictly increase the lexicographic key `(tick, rank)`.

- An emission links parent to child. The child has a higher registration rank and cannot travel backwards in time.
- A state dependency links the previous callback in the same context to the current one. At a later tick the rank may be **lower**, for example when a future root was registered before a zero-delay child.

`causalInvariants` checks direction, contiguous child ordinals, parent order, child counts, wave depth, context continuity, prior values, visit counts and the final state of each chain. The predecessor chain ending at the final cell must account for every visit. These checks run on both histories. `sameHistory` compares every registration and observation, including parent, ordinal, label, payload, previous rank and final cells. Cross-context wall-clock completion order is unobservable. The [negative controls](../tests/dst/causal/controls.clvr) corrupt ten histories without changing the final cells.

The serial oracle selects one pending event by minimum tick and then rank using a linear scan. It registers children immediately. It shares input types, input validation, the unconditional loop classifier and the trace representation with the interpreter. It has its own guard evaluation, checked time addition, child construction, depth calculation and queue.

## Proof for arbitrary finite runs

[Equivalence.lean](../acceptance/causal/Equivalence.lean) models a queue as FIFO lists indexed by natural-number time. A job carries a context and a natural-number payload that can encode a label and data. A handler can use arbitrary deterministic local state and return any finite ordered batch of children with nonnegative delays. There is no bound on the number of contexts, events, waves or ticks in the proof.

| Lemma | Result |
|---|---|
| `projection`, `reorder` | A wave depends on each context's exact sequence of callbacks. Arbitrary interleavings preserving those sequences give equal local states, histories and ordered output batches. |
| `admission` | Reading one batch per frozen parent in registration order gives the serial sequence of children, including when a parent emits nothing. |
| `serialSteps`, `oneWave` | Immediate serial insertion cannot preempt a pending sibling. A full minimum-tick wave equals a sequence of genuine single-event serial pops. |
| `finiteRefinement` | Induction over committed waves gives a serial prefix with the same queues, local states and ordered input/output histories after any finite number of commits. |
| `headUnique`, `serialUnique`, `finiteEquivalence` | The serial minimum and FIFO head are unique. Drained distributed and serial runs from the same configuration agree. |
| `productive`, `finiteProgress` | Every grant consumes at least one serial step. If serial execution drains, the successful grant relation is well-founded, ruling out infinitely many commits. |
| `enabled`, `maximalEquivalence` | Every nonempty abstract queue admits a grant. A maximal finite run therefore ends at the serial result when the serial execution drains. |

The bridge to the implementation requires a complete minimum-tick freeze, exact per-context FIFO execution and complete, exactly-once, ordered child admission. Handlers see their own state, time and event only. A remote read, shared side effect, time regression, cancellation or external injection can invalidate the argument. The proof treats successful commits abstractly. It does not establish that compiled code implements every transition, or that a stalled network will eventually deliver a receipt.

## Executable verification bounds

[The sweep](../tests/dst/causal/explore.clvr) checks the following cases in both optimized native code and ASan/UBSan builds. Counts below are per build.

| Family | Coverage |
|---|---|
| Four-label DAGs | All 3^6 = 729 forward-edge encodings with absent, zero-delay and one-tick edges. Roots 0 and 1 start together. Two guard policies, unconditional and a fixed parity policy. Four separate contexts with all 16 placements, plus all 16 assignments to two shared contexts with all four placements. 116,640 configurations. |
| Worker choices | All legal two-worker callback interleavings within each frozen wave in that family. 175,572 unconditional and 85,302 guarded schedules. Each is run at tick 0 and again at MAX_TICK − 3 with reversed route and manifest order. 521,748 executions. |
| Linear chains | 74,648 runs covering lengths 1 through 6, all binary context sequences, all delays in {0,1,2} and all two-worker placements. |
| Feedback and fan-in | 648 feedback runs over varied start times, delays, placements and directions. 4,374 diamond runs over nine delay pairs, all 243 placements and two directions. |
| Deep recursion | Two chains of 65,536 events with zero or one tick between callbacks. A three-worker loop of 65,534 events crosses worker boundaries for 21,844 laps. |
| [Recovery](../tests/dst/causal/runner.clvr) | 5,981 seeded executions with the Phase 4 host, including lost receipts and summaries, duplicates and retries. Stale traffic is rejected after commit. This samples transport schedules. The separate [fault campaign](recovery.md) and [transfer graph](README.md#exhaustive-transfer-graph) cover protocol transitions under their own bounds. |

Each DAG has at most 12 occurrences, eight from the first root and four from the second. A 12-bit word chooses an owner only when both queues are eligible. Every unused suffix denotes the same execution. The sweep advances by the exact suffix size and rejects misalignment, exhaustion or gaps. No state hashes or random choices prune these schedules. The translated run tests time independence of these particular rules. The abstract theorem also permits time-sensitive handlers when both runs have the same initial times.

[Twelve CleverLang laws](../tests/dst/causal/laws.clvr) cover fixed-width time bounds and translation, guard behavior, a decreasing feedback counter and strict ordering. The verifier requires all twelve kernel proofs and replays the manifest. Lean checks the three top-level results with warnings treated as errors and the standard axiom list checked.

The virtual runtime accepts 1–8 workers and up to 65,536 registrations. A reachable mandatory zero-delay cycle fails with `UNBOUNDED_ZERO`. The classifier removes sinks from the unconditional zero-delay subgraph and checks membership only when a rule runs. Guarded loops can terminate and are allowed. Exceeding the budget returns `REGISTRATION_LIMIT`, which is inconclusive about mathematical termination. Invalid inputs, time overflow and incomplete runs have distinct failure statuses. Only a drained `PASS` history qualifies for equivalence.

## Seeded stress and native replay

The full DST command also runs the [stress campaign](../tests/dst/causal/stress.py) with 256 generated graphs. Run it separately without Lean, or specify a consecutive range of unsigned 32-bit seeds. Add ThreadSanitizer on hosts that support it.

```sh
python3 -B tests/dst/verify.py --stress
python3 -B tests/dst/verify.py --stress --stress-start 256 --stress-count 1024
python3 -B tests/dst/verify.py --stress --stress-tsan --stress-start 4294967264 --stress-count 32
python3 -B tests/dst/verify.py --stress --stress-start 73 --stress-count 1 --record /tmp/graph-73.tape
```

[workloads.clvr](../tests/dst/causal/workloads.clvr) generates 6–18 roots, 10–24 pipeline stages and 3–16 contexts. Busy contexts can own multiple rules. A root registered first can fire after its siblings. The graph includes conditional forks to a shared sink, a second-arrival response and a visit-bounded feedback edge. Time profiles include zero-delay bursts, mixed short delays, large gaps and roots near the timestamp limit. Addressed draws keep the graph stable when placement, service order or transport changes.

[stress.clvr](../tests/dst/causal/stress.clvr) runs every seed three times. Modes 0 and 1 use different worker counts and independent placement, service and fault streams. Mode 2 repeats mode 1 with record, manifest and receipt envelopes passing through the [actor bus](src/bus.clvr), including retransmissions and duplicates. Tree summaries use the existing deferred reduction path. Each run must match the independent serial oracle. Every block of 32 consecutive seeds covers all eight widths and four time profiles.

- Dispatch and completion occur on separate service sweeps. A paused worker may hold an active event. The harness attempts another dispatch and a premature seal while it is busy.
- Every sweep checks queue registrations, active callbacks, completed work, route credits and staged counts. Grant checks scan outstanding ledger entries. Callback checks compare predecessor, state, child count and wave depth against the serial observation. Before commit the staged children must match the next serial registrations exactly.
- The host injects worker and manager pauses, a temporary directional partition, losses of data, manifests, acknowledgements and summaries, duplication, delay and pressure. Coverage uses observed flags. Stale deliveries and timers are retried after commit and during later exchanges. Pending attempts at drain fail the run.
- [port.c](../tests/dst/causal/port.c) independently drives the public pthread port for each mode. A publisher submits the bootstrap callback to a separate owner thread. The callback registers roots, and subsequent callbacks evaluate the CleverLang rule functions and submit their own children. The test compares actual delivery order, all twelve fields of each occurrence and exactly-once release after the owner joins. The serial oracle never supplies a grant or child to the port.
- The six controls corrupt a callback, change a staged payload, drop staged work, alter a native input, run out of simulation budget or permanently lose acknowledgements. Each must yield the expected error. A timeout, silent truncation or incomplete history fails ordinary cases.

Optimized and ASan/UBSan builds must agree on all case summaries and transition digests. The optional TSan build has the same requirements. For the first seed of each invocation the harness also compares complete actor tapes across two processes and against direct delivery, excluding the transport selector and final summary. History equality is field-by-field for every case.

To replay a failure, use its seed with a count of one. The optional recording contains the first seed's mode 2 tape. The first three columns and last three columns are arguments to the operation in column four. Operations 60–63 describe the program, 64–66 describe the serial expectation, 0–7 record host sweeps and worker or barrier actions, 9–14 record transport, and 50–51 summarize the run. The final line begins with `end`. Use the same seed and revision to regenerate a tape for comparison.

Each graph has a 4,096-registration budget and a 131,072-sweep limit. These campaigns exercise a real single-owner pthread port and virtual distributed workers. OS scheduling is uncontrolled on the port. The network fault schedule belongs to the virtual host. Separate machines, process crashes and real network delays remain outside this campaign.
