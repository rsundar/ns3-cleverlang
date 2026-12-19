# Distributed actor runtime architecture

The [actors package](actors/clever.toml) is a single-owner, cooperative actor library written in CleverLang. It can exchange messages between native processes over TCP. The application owns the event loop and the code that runs for each actor. The simulator still uses its [existing worker](runtime/driver.clvr) and [pthread port](runtime/port.c).

**Start here** · [Host integration](actors/integration.md) · [BEAM review](actors/beam-review.md) · [BEAM checklist](#beam-checklist) · [Source map](#source-map) · [Actor lifecycle](#actor-lifecycle) · [Delivery](#delivery) · [Monitors](#monitors) · [Testing](#testing) · [Verification matrix](actors/verification.md) · [Handoff](#handoff)

## BEAM checklist

**11 of 26 selected actor and distribution behaviors are fully represented within the stated bounds. Eight are partial and seven are absent.** This is a project checklist against [Erlang/OTP 29.2](https://github.com/erlang/otp/tree/4a11817e5a5d17296c59884a4639e6e81ea56da3). The rows differ in size and importance. A percentage of the entire VM would be misleading.

A checked box means the specific observable behavior exists for supported inputs and has a local test witness. Partial means a related facility exists with a narrower contract or different behavior. Absent means the API or protocol is missing. The [live differential run](actors/beam-review.md) checked 843 local cases. Other rows rely on source comparisons and local tests.

### Fully represented within the current bounds · 11

The reference contracts are [signals and process monitors](https://www.erlang.org/doc/system/ref_man_processes.html) and [receive expressions](https://www.erlang.org/doc/system/expressions.html). Named scenarios live in [check.py](actors/conformance/check.py). The other witnesses are in [laws.clvr](actors/conformance/laws.clvr) and [graph.py](actors/conformance/graph.py).

- [x] **F01 · Fresh local process identity.** `spawnActor` never reissues an exited actor's serial in the same node session. See `pid_fields` and the stale PID test.
- [x] **F02 · Dead destination.** Sending to a valid PID that has exited silently discards the message at the destination. The stale PID test covers both local and remote delivery.
- [x] **F03 · Signal order.** Delivered signals from one sender to one receiver stay in send order on an intact connection. The finite graph checks two data messages followed by exit.
- [x] **F04 · Independent senders.** A local sender can interleave with a remote sender. The graph admits all four positions of the local message. The three-node test also exercises independent ingress links.
- [x] **F05 · First matching mail.** `step` consumes the oldest matching ordinary message and preserves skipped mail. See `select` and the graph's wildcard receives.
- [x] **F06 · Immediate receive.** A queued match wins over a zero-timeout receive. See `select` and `ordered_exit_trace`.
- [x] **F07 · Correlated normal exit.** An installed monitor yields one normal `DOWN` with the watch reference, ordered after earlier data. See `ordered_exit_trace` and the [live exchange](actors/conformance/peer.clvr).
- [x] **F08 · Absent target.** A watch processed after target exit yields `NOPROC`. See `no-process` and the `exit-*` interleavings.
- [x] **F09 · Observer exit.** Exiting the watcher removes its watches and signals cancellation to the remote target. See `cancel`.
- [x] **F10 · Connection loss.** A local disconnect resolves outstanding remote watches with the equivalent of `noconnection`. Delivered mail survives. See `cut`.

- [x] **F11 · Explicit demonitor (formerly A02).** An owner can withdraw its own process watch and optionally flush the queued notice. See `withdraw`, `correlate` and the withdrawal graph. The API returns the info result for typed references.

### Partial · 8

- [ ] **P01 · Process execution.** `Actor` stores receive state. The host owns program state and dispatches handlers. There are no independent process stacks or crash boundaries.
- [ ] **P02 · Scheduling.** A rotating cursor visits armed actors. Long handlers cannot be preempted. No reduction budgets, priority queues, migration or scheduler pools. Compare the [ERTS scheduler](https://github.com/erlang/otp/blob/4a11817e5a5d17296c59884a4639e6e81ea56da3/erts/emulator/beam/erl_process.c#L9607).
- [ ] **P03 · Message values.** `Signal` copies fixed-width fields. Arbitrary Erlang terms, shared binaries and term matching are unsupported.
- [ ] **P04 · Selective receive.** One exact tag, `ANY` or `DOWN` per wait. `armDown` selects one specific reference. Multiple clauses and guards need additional logic.
- [ ] **P05 · Timeouts.** `advance` and `step` implement owner-driven absolute deadlines. There is no autonomous timer service, delayed send or general timer cancellation. Compare [Erlang time](https://www.erlang.org/doc/apps/erts/time_correction.html).
- [ ] **P06 · Exit reasons.** `stopActor` models normal exit. Notices also represent missing targets and broken connections. Arbitrary exit reasons and exception propagation are missing.
- [ ] **P07 · Flow control.** Bounded data and control capacity produces explicit refusals. BEAM can suspend distributed senders. This API leaves retry policy to its caller. See [send and process flags](https://www.erlang.org/doc/apps/erts/erlang.html).
- [ ] **P08 · Remote messaging.** A connected TCP stream carries ordered custom frames between static peers. Callers establish sockets and drive I/O. The live test covers two processes on one machine.

### Absent · 7

- [ ] **A01 · Links and trapped exits.** No process `link`, `unlink` or `trap_exit`. The `Link` record tracks a network direction.
- [ ] **A03 · Process aliases and priority messages.** No revocable reply address or priority mailbox insertion.
- [ ] **A04 · Registered names.** No local or distributed process registry.
- [ ] **A05 · Remote spawning.** Each owner creates its own actors. No remote spawn request or spawn reply protocol.
- [ ] **A06 · Discovery and membership.** No EPMD, node discovery or automatic connection management. Compare [Distributed Erlang](https://www.erlang.org/doc/system/distributed.html).
- [ ] **A07 · Node monitoring and reconnection.** No heartbeat detector, node subscription API or reconnection with a new peer incarnation. See [net_kernel](https://www.erlang.org/doc/apps/kernel/net_kernel.html).
- [ ] **A08 · Erlang interoperability.** No Erlang handshake, capability negotiation, authentication, atom cache or external term codec. See the [distribution protocol](https://www.erlang.org/doc/apps/erts/erl_dist_protocol.html) and [external term format](https://www.erlang.org/doc/apps/erts/erl_ext_dist.html).

### Beyond the actor checklist

| Layer | Current boundary |
|---|---|
| BEAM execution and ERTS | CleverLang compiles the application. There is no BEAM bytecode loader, [BeamAsm JIT](https://www.erlang.org/doc/apps/erts/beamasm.html), hot code loading, [per-process GC](https://www.erlang.org/doc/apps/erts/garbagecollection.html), dirty schedulers, ETS, NIF ABI or BEAM tracing interface. |
| OTP libraries | No [gen_server](https://www.erlang.org/doc/apps/stdlib/gen_server.html), gen_statem, [supervision tree](https://www.erlang.org/doc/apps/stdlib/supervisor.html) or application restart policy. A monitor only tells the observer what it saw. |
| Project-specific behavior | Session validation, sequence checks, bounded admission and deterministic replay help test our runtime. They receive no extra credit for BEAM coverage. Distributed simulation time and recovery of committed events still require application protocols. |

## Source map

| Start with | What to look for |
|---|---|
| [actors/README.md](actors/README.md) and [actors/clever.toml](actors/clever.toml) | Local example, setup, limits and the standalone package. Import `actors.*` with a path dependency. |
| [actors/ingress/src/ingress.clvr](actors/ingress/src/ingress.clvr) | An optional multi-producer ring accepts mail and ticks. The owner registers under the queue lock and sleeps on a persistent token. See [verification and constraints](actors/ingress/README.md). |
| [actors/src/node.clvr](actors/src/node.clvr) | `Node` owns all actor tables. Follow `spawnActor`, `arm`, `send` and `step` first. Then read `monitor`, `stopActor`, `acceptFrame` and `disconnect`. |
| [actors/src/rules.clvr](actors/src/rules.clvr) | Pure decisions for scheduling, credit limits, routing, settlement and transfer progress. The kernel laws use these same functions. |
| [actors/src/wire.clvr](actors/src/wire.clvr) | `encodeFrame` and `decodeFrame` translate one fixed-size frame. `pushWord` and `readWord` are also used for binary test tapes. |
| [actors/src/transport.clvr](actors/src/transport.clvr) | `Stream` holds partial I/O progress. `pump` advances one nonblocking peer connection. |
| [actors/conformance/peer.clvr](actors/conformance/peer.clvr) | `exchange` is a complete caller loop. It shows how to schedule, rearm, reply, monitor, stop and drain. |
| [actors/conformance/runner.clvr](actors/conformance/runner.clvr) and [clever.toml](actors/conformance/clever.toml) | Test executable. `main` selects TCP with one argument or socket and boundary checks with two. Otherwise `act`, `transfer` and `observe` execute scripted transitions. |
| [actors/verify.py](actors/verify.py) and [actors/conformance](actors/conformance) | Package-local isolated conformance runner, independent oracle and optional OTP probes. |
| [tests/dst/verify.py](tests/dst/verify.py) | CLI dispatch and integration with the serial reference, event engine and pthread tests. |

```mermaid
flowchart TD
    App["Application owner or test runner"] -->|"arm, send, monitor, advance"| N["node.clvr · Node"]
    N -->|"step returns one ResultStep"| App
    N -->|"local DATA"| Mail["Shared inbox scanned by destination PID"]
    Mail -->|"receive scan"| N
    N -->|"remote signal"| Q["Outgoing wire buffer"]
    Q -->|"front for peer"| C["wire.clvr · encodeFrame"]
    C --> L["transport.clvr · pump over TCP"]
    C --> V["runner.clvr · virtual transfer"]
    L --> D["wire.clvr · decodeFrame"]
    V --> D
    D --> R["Remote node.clvr · acceptFrame"]
    R --> M["Remote inbox or monitor state"]
```

The two transport paths are alternatives. The virtual path shares the node and codec with the live path. It bypasses sockets, OS scheduling and the partial-frame logic in `pump`. Both require a single owner for each mutable node.

## Actor lifecycle

`node(id, peers, session, limit)` creates one owner’s state. IDs start at one. The peer count includes the local node. Check `links.len` before use because invalid configuration creates an inert node. A link starts logically connected even before a socket is installed. Use a fresh nonzero session, protocol version and credit limit shared by participants. The PID is `node_id × 2³² + serial`. The session travels in the frame, outside the PID. Discard application handles when changing sessions.

```mermaid
stateDiagram-v2
    [*] --> Unarmed: spawnActor
    Unarmed --> Waiting: arm with tag and deadline
    Waiting --> Waiting: no match and deadline still ahead
    Waiting --> Unarmed: step consumes match
    Waiting --> Unarmed: step returns TIMEOUT
    Unarmed --> Exited: stopActor
    Waiting --> Exited: stopActor
    Exited --> [*]
```

1. The host stores handler state by PID and calls `arm` once per receive. Use `nextWake` to compute the local scheduling deadline after servicing I/O. A second arm while waiting returns `BLOCKED`. Mail can accumulate before a receiver arms.
2. `step` scans the actor table from the rotating cursor. For each waiting actor it scans the shared inbox in insertion order for that destination and tag. Removal shifts subsequent entries. A skipped message remains available.
3. The first match wins even when the deadline has passed by the time `step` runs. If there is no match and `untilTick <= now`, the turn returns `TIMEOUT`. A timeout does not cancel a monitor. `NEVER` is the largest U64 and cannot be reached by `advance`.
4. A successful receive or timeout clears the wait and advances the cursor. The host handles the result and rearms as needed. `IDLE` means this call could not resume anyone. The node can still have queued mail, future deadlines and pending I/O.

**Cost.** In the worst case one turn examines each armed actor against the whole inbox. Exited actor slots remain allocated. Optimize these scans only with tests for skipped mail, timeouts and cursor fairness.

## Delivery

### Local and remote ownership

`send` requires a live local source and a structurally valid destination. Local delivery calls `enqueue` immediately. Remote delivery appends a sequenced frame to `Node.wire`. `front(n, peer)` returns the oldest frame for that peer, even when frames for other peers are interleaved in storage.

| Boundary | What succeeds | What remains unknown |
|---|---|---|
| `send` returns `OK` | The local destination was handled or a remote frame was queued. A dead local destination discards it. | Whether a handler ran |
| `pump` finishes writing a frame | The socket accepted the bytes. `sent` removes that peer's head. | Whether the remote runtime accepted the signal |
| `acceptFrame` returns `OK` | The receiver handled the signal and advanced `accepted`. This includes discards to dead destinations. | Whether a live actor consumed any queued message |
| `step` returns `OK` | The host received one matching signal. | Whether application work completed or was persisted |

The virtual `transfer` removes the sender's head **after** successful remote admission. Live TCP removes it **after** the last socket write. This difference matters for disconnect tests. A successful send cannot justify advancing distributed simulation time.

### Frame and sequence rules

[wire.clvr](actors/src/wire.clvr) writes version 2 as nine little-endian U64 words. The full frame is 72 bytes. Upgrade both peers together and start a new session. Version 1 lacks the cancellation acknowledgement and is rejected.

| Byte offsets | Fields | Receiver checks |
|---|---|---|
| 0, 8, 16 | Version, session, sequence | Exact length and version, matching session, contiguous nonzero sequence |
| 24, 32, 40 | Kind, source PID, destination PID | `DATA`, `WATCH`, `DIED`, `CANCEL` or `CANCELLED`. The source belongs to the configured peer and the destination belongs here. |
| 48, 56, 64 | Tag, value, monitor reference | `DATA` requires a user tag and zero reference. Control frames require a nonzero reference and kind-specific fields. |

`decodeFrame` returns an invalid zero frame for wrong length or version. Always pass the result through `acceptFrame`. Each peer has separate outbound `issued` and inbound `accepted` counters. They cover both data and control. `STALE` suppresses an old sequence without checking payload equality. `GAP` rejects a jump. `BLOCKED` leaves the inbound counter unchanged. The live adapter discards a stale frame, retains a blocked frame and disconnects on a gap or malformed frame.

### Running a TCP peer

Use [runner.clvr](actors/conformance/runner.clvr) for socket setup and [peer.clvr](actors/conformance/peer.clvr) for the handler loop. The example actively polls for a bounded test. A long-running host should wait on readiness or a deadline when idle.

1. Establish a trusted connection. Call `Net.setNonBlock` and bind one `Stream` to the configured peer and socket. The caller must establish trust outside this adapter. The adapter has no security handshake.
2. Alternate actor turns with `pump(node, net, stream, chunk)`. The positive chunk size caps each direction independently. One call attempts at most one write and one read. `written` is the offset into the current outbound frame. `have` counts buffered inbound bytes.
3. If remote admission blocks, make room in the destination mailbox and retry the same stream even when no new socket bytes arrive. Outbound writes can still progress. Do not call `sent` separately or replace the partial frame's head.
4. On EOF, an I/O failure or an invalid frame, inspect link state, close the socket and resolve the session at the application layer. A partial frame at EOF is invalid. Each owner observes disconnection independently.

### Capacity and blocking

| Resource | Current limit |
|---|---|
| Configuration | 1–256 nodes, `limit` of 1–4,096 and `peers × limit <= 8192` |
| Local actors | 4,096 lifetime serials per node |
| Data | `limit` per destination mailbox and per outbound peer. New data stops when total inbox length reaches 65,536. |
| Notifications | Active and retiring watches plus unconsumed `DOWN` notices share `limit` slots. Reserved notices can still enter a full data inbox. |
| Remote control | Per peer, requests and reserved cancellations use up to `3 × limit`. Observers and queued replies use up to `limit`. They share a FIFO with data. |

See the [crossed cancellation trace](actors/verification.md#why-the-monitor-protocol-changed) for the admission deadlock corrected by these budgets. An incoming WATCH that violates the reply budget or lacks sequence space is invalid. A live stream disconnects on this error.

**A possible stall.** Suppose a one-slot mailbox contains tag 1 and waits only for tag 2. The next frame is another tag 1, ahead of tag 2. Admission blocks, and a later control frame on the same link also waits. Separate capacity cannot bypass FIFO. Consume unmatched data, restrict outstanding requests or set an explicit recovery deadline. Diagnose the blocked head, receive filter and deadline before interpreting an idle turn as deadlock.

## Monitors

`watching` records local subscriptions. `observers` records subscriptions to local targets. Distinguish the signal kind `DIED` from the mailbox tag `DOWN`. The notice carries the original reference and a reason in `value`. Use `armDown` to select one reference, or `arm` with DOWN to accept any notice and demultiplex in the handler.

```mermaid
sequenceDiagram
    participant A as Watcher A
    participant N as Node 1
    participant R as Node 2
    participant B as Target B
    A->>N: monitor A B
    N-->>A: local reference
    N->>R: WATCH with reference
    alt B alive on admission
        R->>R: Record observer
        B->>R: send final reply
        B->>R: stopActor
        R->>N: DATA reply
        R->>N: DIED with NORMAL and reference
    else B already absent
        R->>N: DIED with NOPROC and reference
    end
    N->>N: Resolve watch and enqueue DOWN
    N-->>A: step returns matching mail
```

The normal path assumes an intact connection and capacity. A queued reply precedes its normal exit notice in the inbox. An actor selecting `DOWN` can still skip that earlier reply. With `ANY` the reply comes first.

- **Explicit withdrawal.** `demonitor(n, watcher, ref, flush)` removes an active watch with the same cancellation protocol as exit. With flush enabled it can also remove a queued notice. A pending receive remains armed.
- **Watcher exits first.** Move remote watches from `watching` to `retiring` and queue `CANCEL` for each. A peer that removes an installed observer replies with `CANCELLED` (kind 5, tag ANY, value zero, original reference). Otherwise an earlier `DIED` settles the watch. Either reply releases a retiring slot silently. A further reply with a fresh sequence and no matching reference is invalid.
- **Connection fails first.** `disconnect` drops this peer's outbound frames and remote observer records. It releases retiring slots for this peer and resolves active watches with `DISCONNECTED` while retaining earlier delivered mail. An isolated target may still be running.
- **Return values differ by API.** `monitor` returns a nonzero reference or zero on refusal. `spawnActor` returns a PID or zero. Only status-returning operations use `OK` and the other status constants.

## Testing

Run from the repository root on a POSIX host with CleverLang 0.2.3, Clang, Python 3.9+ and loopback access. Set `CLEVER` to the CLI path if needed. Start with one local replay. The full proof and verification passes take several minutes.

```sh
python3 -B actors/verify.py --scenario withdraw
python3 -B actors/verify.py --ingress
python3 -B actors/verify.py --beam  # optional, requires erl and erlc
python3 -B tests/dst/verify.py --actor-scenario cut
python3 -B tests/dst/verify.py --actors
python3 -B tests/dst/verify.py
./tests/verify.sh
```

The package commands work without the simulator. The simulator CLI preserves the existing actor-only and single-scenario entry points. The complete DST command also checks serial workloads. The shell suite includes all default checks.

```mermaid
flowchart TD
    G["graph.py and check.py"] --> T["Completed command tape"]
    T --> O["oracle.py · Python model"]
    T --> N["runner.clvr · native process"]
    O --> E["Expected rows"]
    N --> A["Observed rows"]
    E --> V["check.py · validate"]
    A --> V
    V --> F["First mismatch and replay name"]
```

### How to reproduce a failure

[check.py](actors/conformance/check.py) prints the failing scenario, step, command and expected and observed rows. Rerun the exact scenario with `--actor-scenario NAME`. Examples include `cross-cancel`, `head-block`, `cut-ack`, `exit-4`, `race-0`, `edge-100` and `seed-42`. Record the commit and toolchain too. Enumeration changes can renumber generated edge names.

- **Commands** contain six U64 words in the order `op, side, p, q, x, y`. Missing arguments are zero. See `act` in [runner.clvr](actors/conformance/runner.clvr). Operation 0 resets both nodes. Operations 1–9 are spawn, send, move, arm, step, clock, monitor, exit and cut. Operation 10 queries the single-reference transition table. Operations 11 and 12 withdraw a monitor and arm a reference-specific receive.
- **Observation rows** start with 23 words. First comes the API result followed by `kind, src, dst, tag, value, ref`. For each node in order, read `now, inbox length, wire length, watching length, observers length, issued, accepted, connected`. Resets emit no row. Reset with `q = 1` adds both [logical snapshots](actors/conformance/snapshot.clvr) after each subsequent row. Serial mailbox replay uses the compact form.
- **Clock isolation** comes from [host.py](actors/conformance/host.py). The child runs a prepared file. A competing Python thread exercises GIL contention. Only scripted `advance` calls change the actor clock. A process watchdog can fail the test without supplying time to any actor.

### What the checks establish

See the [verification matrix](actors/verification.md) for the 69 runtime functions, 69 kernel claims, executable witnesses and limits. The [refinement checks](actors/conformance/refinement.py) compare exact per-PID mail, wait state, registrations, links and encoded frames. They also check monitor transitions against the kernel-verified reference model.

- [Concurrent ingress](actors/ingress/README.md) adds 27 kernel laws, checks 31,894 queue transitions and replays all 210,834 edges of the [producer cancellation models](actors/ingress/README.md#cancellation-graphs). It also tests real executor threads under ThreadSanitizer. The owner remains the only task that mutates the node.
- [Seven graphs](actors/conformance/graph.py) cover 4,394 states and 12,351 attempted transitions across FIFO delivery, crossed cancellations, independent disconnects, receive filters, withdrawal and a cyclic scheduler. Every one of the monitor model’s 29 state-changing edges has a replay witness.
- [Native campaigns](actors/conformance/check.py) check 12,660 schedules and 203,225 steps under normal execution, Python interpreter contention and AddressSanitizer. [Nineteen compiled mutations](actors/conformance/mutations.py) must each produce a specific replay mismatch.
- [Boundary checks](actors/conformance/boundaries.clvr), [147 socket pairs](actors/conformance/sockets.clvr) and a [two-process TCP exchange](actors/conformance/peer.clvr) cover exhaustion, partial frames, blocked admission, EOF and 64 request/reply pairs. Real multi-host failures and arbitrary application progress remain outside this scope.

### Simulator boundary

The [serial model](acceptance/dst/model.clvr) supplies callback order to `check_mailboxes` in [mailboxes.py](tests/dst/mailboxes.py). It routes packet arrivals across two actor nodes and departures locally. The check exercises 1,756 workloads and 135,975 mailbox operations. The adapter packs the corpus tick and payload into 32 bits each. This is a test encoding.

`Node.now` governs actor waits. The [event worker](runtime/driver.clvr) commits model time. Elapsed machine time measures execution. Keep these three clocks separate. An empty inbox cannot establish distributed quiescence. Per-peer FIFO cannot decide which of two same-tick packets wins a simulated queue. The [virtual coordinator](distributed/src/waves.clvr) now establishes same-tick order across separate worker queues in one process. The [binary synchronization trees](distributed/hierarchy.md) reduce queue heads, sealed workers and settled sources. The [transfer barrier](distributed/src/transfer.clvr) requires acknowledgements for all nonempty batches before the next round. The [virtual actor adapter](distributed/src/bus.clvr) carries serialized events, manifests and receipts. The [recovery layer](distributed/src/recovery.clvr) retains attempts across transient loss. The [fault host](tests/dst/faults/host.clvr) schedules retries in virtual time. See [failure handling and replay](distributed/recovery.md) and the [implementation checklist](distributed/README.md) for bounds and deployment work.

The [Phase 5 process runtime](cluster/README.md) connects [independent event workers](cluster/src/worker.clvr) to a [coordinator](cluster/src/coordinator.clvr) through [loopback TCP](cluster/src/wire.clvr). Workers execute the causal callbacks. The coordinator mirrors queue metadata and validates registrations and receipts. In [hierarchical mode](cluster/README.md#hierarchical-coordination) one or two [managers](cluster/src/manager.clvr) aggregate heads, seals, settlements and shutdown across disjoint [owner ranges](cluster/src/reduction.clvr). The root still checks each callback and receipt. The [process suite](tests/dst/process/check.py) records transmitted frames and compares both topologies against the serial oracle. The [state checker](tests/dst/process/graph/main.clvr) verifies each possible bounded reduction against an independent flat calculation.

## Handoff

1. **Choose one open checklist row.** For scheduling (P02), start with [the owner protocol](actors/integration.md#parking-a-host) and preserve [producer cancellation](actors/ingress/README.md#cancelling-a-producer) when changing the scheduler. Protected workers must survive producer exit. Keep node mutation single-owner.
2. **Write the distinguishing trace first.** Add the reference transition to [oracle.py](actors/conformance/oracle.py), a named schedule to [check.py](actors/conformance/check.py) and the corresponding operation to [runner.clvr](actors/conformance/runner.clvr). Extend [graph.py](actors/conformance/graph.py) only with explicit bounds and a progress argument.
3. **Change the smallest production surface.** Keep owner state in [node.clvr](actors/src/node.clvr). If bytes change, version [wire.clvr](actors/src/wire.clvr) and test both the old-version rejection and fragmented live delivery. Preserve pending offsets in [transport.clvr](actors/src/transport.clvr).
4. **Close the evidence gap.** Add a law for a local invariant or a focused native witness, a negative control where practical, then run the relevant commands above. Update the checklist, counts, [verification matrix](actors/verification.md) and [API guide](actors/README.md) together. Keep the event engine independent until the distribution protocol supplies safe simulation grants.
