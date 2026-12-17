# Actor verification matrix

Run `python3 -B verify.py` in this package. For a single trace use `python3 -B verify.py --scenario cross-cancel`. The [host contract](integration.md) explains the owner loop and the [API guide](README.md) describes backpressure.

The [driver](conformance/check.py) discovers law files, tests them, generates proof manifests and verifies them again. It requires exactly 69 unique Clever kernel results, checks names against declarations and checks this matrix for missing functions or laws. The inventory is a maintenance check. Each row distinguishes the actual theorem from the additional code exercised by tests.

## Runtime obligations

The production functions live in [node.clvr](src/node.clvr), [rules.clvr](src/rules.clvr), [wire.clvr](src/wire.clvr) and [transport.clvr](src/transport.clvr). The [original laws](conformance/laws.clvr) contribute seven claims, the [decision and accounting laws](conformance/rules.clvr) contribute 42, the [monitor model](conformance/credits.clvr) contributes 12 and the [embedding laws](conformance/embedding.clvr) contribute eight. There are 63 bit-vector proofs under their stated guards and six kernel evaluations of closed propositions.

| Production functions | Kernel claim and its scope | Executable witness |
|---|---|---|
| `node`, `configured` | Constructor branches checked by tests. Bounds are premises of the arithmetic proofs. | Invalid configuration in laws.clvr, initial snapshots and `bounds` |
| `pidOf`, `localPid`, `home`, `slot`, `addressable`, `validPid` | Field inversion and separate owner ranges in `pid_fields`, `disjoint_owners`, `route_isolation` | Invalid destination, wrong owner and three-node fan-in |
| `canSpawn`, `spawnActor`, `alive` | Next serial is fresh and bounded in `spawn_unique`, `bounded_spawn` | 4,096 spawn/stop pairs, exhaustion, stale PID sends and per-step checks against resurrection |
| `advance`, `clockAllowed` | `monotonic_clock`, `deadline_stays_due` exclude regression and losing a due deadline | `bounds`, `select`, every clock observation |
| `arm`, `receiveStatus`, `step`, `emptySignal` | `receive_priority`, `no_spurious_timeout`, `infinite_wait` classify the result given match availability | 60 race schedules, blocked rearm, IDLE and TIMEOUT rows, exact wait records |
| `scanIndex`, `step` | `scan_bounded`, `scan_no_repeat`, `scan_progress` give a permutation and decreasing distance for a continuously ready actor at fixed membership | `fair` and cyclic turn graph |
| `matches`, `selectable`, `step` | `selective`, `mailbox_isolation` characterize eligible messages | `select`, `head-block`, first match compared with per-PID lists |
| `sourceIndex`, `erase`, `removeFrame` | `erase_excludes_removed`, `erase_preserves_fifo`, `erase_keeps_survivors` prove the index mapping for a valid removal | Exact surviving mailbox, registration and frame order |
| `send`, `enqueue`, `dataSpace`, `userTag` | `mailbox_bound`, `release_reopens`, `reserved_tags`, `data_domain` cover data admission and tags | `blocked`, `bounds`, FIFO graph, socket retry, stale destinations and a 65,536-entry inbox fixture |
| `pending`, `requests`, `replies`, `requestSpace`, `replySpace`, `issueSpace` | `control_partition`, `crossing_watch`, `watch_head_fits`, `last_sequence_reserved` bound control use and reserve sequence space given the obligation counts | `cross-cancel`, churn and dual graphs, near-maximum sequence fixture |
| `front`, `sent`, `queueRemote` | `fifo_initial`, `enqueue_conserves`, `dequeue_conserves` preserve issued minus removed equals queued | Every virtual frame and sequence, wrong head sequence, socket write completion |
| `sequence`, `acceptFrame` | `next_only`, `no_replay`, `gap_rejected`, `accepted_once` cover contiguous admission, replay and gaps | `wire`, FIFO duplicates and last U64 sequence |
| `validRoute`, `validFields`, `wellFormed`, `acceptFrame` | `route_isolation`, `data_domain`, `control_domain` enforce session, endpoints and field domains | `old-protocol`, forged control, wrong session and ingress link |
| `sameWatch`, `watchIndex`, `watchSpace`, `monitor` | `watch_key`, `watch_bound`, `pool_initial`, `pool_admit` cover identity, capacity and allocation | `retire`, `no-process`, serial exhaustion and self-monitor |
| `stopActor`, `notifyDown`, `disconnect`, `step` | `pool_retire_or_notify`, `pool_release` preserve the slot bound. `ordered_exit_trace` evaluates one concrete data, duplicate and exit trace. | 35 exit schedules, `cut`, loss graph, same reference from two peers and ordered TCP exit |
| `settlement`, `acceptFrame` | `settlement_exclusive`, `cancellation_never_delivers`, `orphan_reply_rejected` separate notification, silent release and invalid reply | `cancel`, `retire` and forged reply |
| `monitor`, `stopActor`, `acceptFrame`, `disconnect`, `step` | Single-reference abstraction. `credit_base`, `credit_inductive`, `credit_coverage`, `at_most_one_notice`, `no_notice_to_retired`, `terminal_reply_releases`, `progress_rank`, `no_stuck_cancellation` | All ten states and all 29 state-changing edges, including seven `cut-*` stages |
| `lowByte`, `restBytes`, `joinByte`, `pushWord`, `readWord`, `encodeFrame`, `decodeFrame` | `byte_inverse`, `byte_canonical`, `eight_bytes_exhaust_word` establish the word decomposition | Independent little-endian bytes, bit patterns, truncated, oversized and old-version frames |
| `stream`, `pump`, `transferSize`, `validProgress` | `safe_chunk`, `strict_fragment_progress` bound a successful fragment and decrease bytes remaining | All chunk budgets 1–72, retained frame retry, EOF prefixes 0–71, malformed frames and loopback |

## Host integration

| Production functions | Kernel claim and its scope | Executable witness |
|---|---|---|
| `armDown`, `armReceive`, `firstMatch`, `referenceMatches` | `reference_exact`, `ordinary_receive` distinguish reference selection from an ordinary tag wait | `correlate` skips a different DOWN and earlier data |
| `nextWake`, `earlierWake` | `wake_inductive`, `wake_ready`, `wake_minimum`, `wake_order` bound the fold and characterize its answer | Every detailed snapshot, the receive graph and `wake` |
| `demonitor`, `withdraw`, `ownsReference` | `withdrawal_key`, `flush_isolated` cover ownership. `withdraw_suppresses`, `flush_postcondition`, `withdraw_idempotent`, `retain_queued` apply to one abstract reference. | Withdrawal graph, `withdraw`, `correlate` and `cut-*` |

## Why the monitor protocol changed

With version 1 and a limit of one, each node could create a watch, stop its watcher, then repeat with a second watcher. When deliveries were delayed, both directions held `WATCH, CANCEL, WATCH, CANCEL`. All four control slots were taken. Neither receiver could admit the opposite WATCH because it needed room to answer. Every actor had stopped. Both admission attempts returned `BLOCKED` indefinitely.

Version 2 keeps a retiring watch charged until a matching `CANCELLED`, a racing `DIED` or a local disconnect. A matching cancellation converts the installed observer into one reply. If the target already sent `DIED`, the cancellation needs no second reply. The same retirement rule applies when a live watcher withdraws a remote subscription. A second monitor at capacity returns zero and the caller can retry after service. An old peer cannot implement this contract. Upgrade both ends, configure the same limit and start a fresh session.

For limit L, active watches plus retiring watches plus queued notices stay at or below L. Per peer, queued requests plus reserved cancellations use at most 3L. Installed remote observers plus queued replies use at most L. A pending WATCH still owns one of the originator's L slots, so at most L−1 other obligations from that originator can occupy the response budget. This argument assumes a compliant sender, an intact session and sufficient sequence space. The implementation rejects invalid obligations and sequence exhaustion at WATCH admission. Ordinary data ahead of control still respects FIFO.

The kernel checks an eight-bit model of one reference. One bit each records active, retiring, WATCH pending, installed, DIED pending, CANCELLED pending, notice queued and notice consumed. From initial value 5, exactly ten of 256 patterns satisfy the invariant and all ten are reachable. Each state-changing transition decreases a rank. A stalled host can still repeat a no-op forever. The cancellation theorem supplies a path to settlement under service.

The [native runner](conformance/runner.clvr) exports the same transition table for 256 inputs and ten operation codes. [refinement.py](conformance/refinement.py) projects each intact-link reference onto it and checks transitions, including the cutting owner's first disconnect. The peer may still have buffered work after one endpoint disconnects. After that point we check local invariants and both snapshots. This avoids assuming both endpoints see failure simultaneously.

## Finite interleavings

[graph.py](conformance/graph.py) explores exact state tuples breadth first. It includes program positions and observable history where required. Every productive edge and disabled attempt gets a shortest-prefix replay. Changed counts and safety cutoffs fail the run.

| Model and schedule prefix | States | Edges | Disabled | Terminals | Checked property |
|---|---:|---:|---:|---:|---|
| FIFO, `edge-*` | 200 | 362 | 368 | 8 | One preinstalled watch, two ordered sends, one local sender, one data slot, at most one duplicate. Four possible receive histories and a drained exit. |
| `churn-*` | 1,468 | 3,480 | 0 | 13 | Two watch/exit sequences per side, limit one, all shuffles and deliveries. |
| `dual-*` | 2,279 | 5,700 | 0 | 6 | Same programs at limit two, allowing overlapping watches. |
| `loss-*` | 235 | 454 | 74 | 20 | Each side monitors, exits and cuts. One endpoint may remain connected temporarily. |
| `turn-*` | 25 | 50 | 0 | 0 | Three continuously ready actors, rearm after each turn with timeout or data. No three successive turns skip any actor. |
| `receive-*` | 124 | 448 | 1,288 | 2 | One receiver, one sender, capacity one. All sends of tags 1 and 2, receive filters 0/1/2, deadlines 0/1/NEVER, advance to 1, step and exit. Unchanged attempts include successful no-ops. |
| `withdrawal-*` | 63 | 127 | 0 | 2 | Cross one remote watch and target exit with all transfers, both flush options, reference receive and repeated flush. Check info, timeout, delivery and drained terminals. |
| Sum across models | 4,394 | 10,621 | 1,730 | 51 | The cyclic scheduler is designed to run forever. |

For the finite control programs, each client operation advances a program counter even on a refused watch. Between client operations every successful transfer decreases a weighted sum of pending requests (two each) and replies (one each). Nonterminal dead ends fail. For the scheduler, remove the edges serving a chosen actor. No path of length three may remain. Repeat for each actor. Progress assumes the host keeps taking enabled actions.

### Embedding and compatibility checks

The [concurrent ingress package](ingress/README.md) adds 27 kernel laws, four queue graphs and two [cancellation graphs](ingress/README.md#cancellation-graphs), native queue replays, memory histories, explicit deadlock controls and sanitizer runs. These counts are separate from the core totals below. Run `python3 -B verify.py --ingress` for these checks alone.

A separate [parking model](conformance/parking.py) checks the original split-registration design with two producers publishing twice each. It covers 751 states and 1,808 edges. All paths drain under the model’s sequentially consistent actions. Removing the recheck, signalling before publication or losing a wake between registration and parking each produce a stuck witness. This model is separate from the seven native-replayed graphs. See the [owner protocol](integration.md#parking-a-host).

Use `python3 -B verify.py --beam` for the [843 live OTP probes](beam-review.md#reproduce-the-review). No Erlang toolchain is required for the core verification command.

## Native comparison and limits

The [oracle](conformance/oracle.py) stores a list per live PID and directional queues. Production uses a shared inbox. In addition to results and counters, [snapshot.clvr](conformance/snapshot.clvr) serializes slot liveness, waits, deadlines, selected references, next wake time, cursor, reference serial, all mail in per-PID order, subscriptions, pending cancellations, link state and every queued frame. The oracle independently packs the expected bytes. The comparison ignores physical allocation and the relative placement of messages for different destinations.

The 12,351 graph attempts plus 22 focused scripts, 35 exit interleavings, 60 timeout races and 192 seeds produce 12,660 schedules and 203,225 native steps. Each batch runs twice, once under Python interpreter contention, and once more with AddressSanitizer. The host prepares all virtual clock changes before launch. [Mutation checks](conformance/mutations.py) require 19 defective binaries to compile, complete normally and disagree with their expected trace. A crash fails the check.

[Boundary tests](conformance/boundaries.clvr), [147 local socket pairs](conformance/sockets.clvr) and a [64-request loopback exchange](conformance/peer.clvr) run with both ordinary and instrumented binaries. Virtual delivery removes a head on admission. TCP removes it after the last write. The socket tests cover that distinction with a blocked receiver. Applications can reuse the compact row format in a separate integration suite.

**Scope.** The kernel establishes word-level properties, inductive abstractions and the stated closed computations. The mutable buffer loops, compiler, allocator and OS rely on executable evidence. Each node and stream must have a single owner. ASan checks exercised memory accesses and cannot establish freedom from races under concurrent mutation. Multi-host scheduling, eventual network service, arbitrary application progress and equivalence to BEAM remain outside this evidence. In particular `head-block` reproduces a full mailbox hiding a desired tag behind an unmatched frame. An application deadline and subsequent draining restore progress.
