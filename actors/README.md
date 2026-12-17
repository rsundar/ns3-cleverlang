# Distributed actors in CleverLang

This package provides cooperative actors, monitors and ordered transport independent of the ns-3 event engine. It imports no scheduler, simulation clock, C port, Python or Erlang code. It uses the CleverLang standard network capability for sockets.

[Architecture and BEAM checklist](../architecture.md) · [Source map](../architecture.md#source-map) · [Agent handoff](../architecture.md#handoff)

## First run

From the repository root with CleverLang 0.2.3, Clang and Python 3.9+ on a POSIX host with loopback enabled, run the following commands.

```sh
python3 -B tests/dst/verify.py --actors
python3 -B tests/dst/verify.py --actor-scenario cut
python3 -B tests/dst/verify.py
```

The first checks the actor API, proofs, schedules, GIL isolation, two-process TCP exchange and negative controls. The second replays one virtual tape without sockets. The third includes both the actor checks and the existing event-engine tests, plus a mailbox replay of the full callback corpus. The [repository suite](../tests/verify.sh) also runs synchronization and benchmark correctness checks. The proof of a concrete ordered exit can take several minutes on a cold run.

## Embedding

Add a path dependency on this directory as `actors`. A node has one owner. Application code owns handler state keyed by PID. It requests a receive with `arm`, invokes `step` and calls the handler for the returned destination. Each successful turn removes exactly one matching message or delivers one timeout. A handler can send, change its state and rearm. Keep handlers bounded. The runtime cannot preempt an arbitrary function.

```
import actors.*

fun exchangeLocally(): Bool {
  var n = node(1u64, 1u64, 17u64, 4u64)
  val client = spawnActor(n)
  val server = spawnActor(n)
  val ref = monitor(n, client, server)
  if (ref == 0u64) { return false }
  if (arm(n, server, 10u64, NEVER) != OK) { return false }
  if (send(n, client, server, 10u64, 42u64) != OK) { return false }
  val turn = step(n)
  turn.status == OK && turn.signal.dst == server && turn.signal.value == 42u64
}
```

For two native nodes, the [request and reply example](../tests/dst/actors/peer.clvr) runs the same transitions with a real [TCP adapter](src/transport.clvr). Establish one trusted stream per peer, associate it with a configured peer ID, call `Net.setNonBlock`, then create `stream(peer, handle)`. Drive `pump` with a positive byte budget on readiness and after freeing capacity. Interleave socket work with actor turns. The caller closes the socket when the session ends. The adapter retains a partial read and write offset, so keep the stream paired with its original node. Never call `sent` independently on a peer owned by a live stream.

## Semantic contract

The reference is the [Erlang process and signal model](https://www.erlang.org/doc/system/ref_man_processes.html). The following subset is deliberate.

| Operation | Observable behavior |
|---|---|
| `node(id, peers, session, limit)` | Static, one-based node IDs. The peer count includes the local node. Use the same fresh nonzero session on every participant. Invalid configuration produces an inert node with no links. |
| `spawnActor` | Returns a session-scoped PID with a node number and a monotonically issued local serial. Zero signals failure. Exited serials are never reused within the session. |
| `send` | The source must be live and local. A message has a nonreserved U64 tag and a U64 value. A successful local send to an absent process is discarded. A successful remote send means queued locally. No delivery or execution acknowledgment is implied. |
| `arm` | Wait for any message, a specific tag or DOWN until an inclusive absolute deadline. NEVER disables the deadline. A second pending receive returns BLOCKED. |
| `step` | Round-robin over waiting actors. Match the oldest eligible message, preserving all skipped mail. An already available match wins over timeout. Returns IDLE when no receive can finish. |
| `advance` | Only the owner changes the node's integer host clock. Reject regressions and the reserved NEVER value. The host chooses when to advance. |
| `monitor` | Returns an observer-node reference or zero on refusal. A remote watch becomes effective when the peer accepts it. A dead target yields NOPROC. Each accepted watch reserves capacity for one terminal notice. |
| `stopActor` | Normal exit removes local mail and cancels outgoing watches. Surviving watchers receive DOWN with the matching reference after previously sent signals on that path. A late DOWN to an exited watcher is harmless. |
| `disconnect` | Terminal for this peer and session. Drop unsent frames, retain delivered mail and resolve remaining local watches once with DISCONNECTED. The remote actor may still be alive. Each endpoint observes connection loss independently. |

Every directed peer connection is FIFO. This is stronger than Erlang's ordering between a single sender and destination. Independent links and local sends can race. The application owns ordering across them. There is no global execution order, persistent replay, implicit reconnection or exactly-once guarantee after failure.

## Bounds and backpressure

The [node implementation](src/node.clvr) admits up to 256 nodes, 4,096 lifetime actor IDs per node and a limit of 1 through 4,096 with `peers × limit <= 8192`. These are engineering bounds for a correctness baseline. Actor and message buffers grow on demand. The program's total heap must accommodate all its nodes.

- Per-actor data capacity and per-peer outgoing data capacity are each `limit`. New data also stops when the shared local inbox reaches 65,536 entries. The inbox is scanned linearly.
- Active local watches and undelivered DOWN messages together consume at most `limit`. Control frames and reserved control obligations use up to four times the limit per peer. Senders should handle BLOCKED explicitly. A monitor uses zero for failure.
- Control capacity allows exit while the data queue is full. Earlier data still precedes later control traffic. A permanently unread mailbox can stall its entire connection. A selective receiver waiting for a later frame behind a full queue can create an application deadlock. Bound outstanding sends and drain unmatched traffic or fail the session.
- The [wire codec](src/wire.clvr) encodes nine little-endian U64 words in 72 bytes. Fields are version, session, sequence, kind, source, destination, tag, value and monitor reference. Tags zero and U64 maximum mean ANY and DOWN. Never serialize addresses or native handles.
- Sequence numbers start at one. A blocked frame retains its place. A repeated accepted sequence is stale and never redelivered. Gaps and invalid frames fail the live connection. Virtual tests also inject malformed attempts directly at the admission boundary and check that rejection leaves the node unchanged.

TCP tests bind to loopback. The adapter expects trusted peers and does not implement authentication, encryption, membership discovery or peer negotiation. The node state is single-owner. Shared-memory synchronization, supervision trees, linked exits, hot code loading, Erlang term matching and BEAM wire compatibility are outside this release.

## What the deterministic tests establish

The [native controller](../tests/dst/actors/runner.clvr) reads a completed tape in a separate process. It runs production node transitions and the same frame encoder and decoder used on TCP. No Python callback advances a clock or selects a delivery at run time. A [Python oracle](../tests/dst/actors/oracle.py) uses per-actor lists and separate directional queues. Each row checks status, signal fields, clocks, mailbox and wire counts, monitor counts, send and receive sequences and link state. Repeat the native run with a busy Python thread and compare every byte.

| Evidence | Scope |
|---|---|
| [CleverLang laws](../tests/dst/actors/laws.clvr) | Six bit-vector claims about sequence handling, tag selection and PID fields, plus one concrete ordered-exit trace evaluated by the kernel. Additional tests cover three-node fan-in, invalid frames and stale PIDs. |
| [Finite graph](../tests/dst/actors/graph.py) | A watcher, two FIFO sends, normal exit, a concurrent local sender, one data slot per queue and at most one duplicate. The reference explores 200 states, 362 productive edges and 368 disabled attempts. All eight terminal states drain with four possible histories. Each edge and disabled attempt is replayed from a shortest prefix against the native API. |
| [Campaigns](../tests/dst/actors/check.py) | Seven focused scripts, 35 monitor/exit interleavings, 60 timeout races, 730 graph replays and 192 seeded scripts. In total 1,024 schedules and 38,010 steps. Try names such as `select`, `exit-4`, `race-0`, `edge-100` and `seed-42`. |
| [Negative controls](../tests/dst/actors/mutations.py) | Six separate compiled changes to selection, deadlines, fairness, duplicate handling, saturation and disconnect reasons. Each must finish normally and produce a wrong step in its witness. |
| [Live adapter](../tests/dst/actors/live.py) | Two independent native processes use 7-byte and 11-byte chunks. Verify 64 request/reply pairs, then an ordered DOWN and drain. Python only starts processes, passes the listener port and enforces watchdogs. |
| Serial corpus | Replay 1,756 workloads through two nodes with a source actor per packet and three destination actors. Pack the corpus's 32-bit tick and payload in the message value. Each remote arrival and local departure must match a prior emission, destination, tag and value. Check for residual mail. The serial trace supplies dispatch order. |

The graph is exhaustive for its declared actions and finite bounds. It does not establish unbounded liveness or equivalence for hidden native states. The serial corpus test exercises message transport and selective delivery. Distributed simulation time, tie-breaking and cluster-wide termination remain separate future work. The event engine is unchanged.
