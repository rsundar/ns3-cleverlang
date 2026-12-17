# Distributed actors in CleverLang

This standalone CleverLang package provides cooperative actors, process monitors and ordered transport. The host owns execution and time. Only the socket adapter needs the standard network capability. The optional Python and Erlang tools are verification dependencies.

[Concurrent ingress](ingress/README.md) · [Host integration](integration.md) · [Verification matrix](verification.md) · [BEAM source review](beam-review.md)

## First run

From this directory with CleverLang 0.2.3, Clang with address, undefined behavior and thread sanitizers and Python 3.9+ on a POSIX host with loopback enabled, run the following commands.

```sh
clever run example/consumer.clvr exchange --target c
python3 -B verify.py --scenario withdraw
python3 -B verify.py
python3 -B verify.py --ingress
python3 -B verify.py --beam
```

The third command checks the isolated package, kernel proofs, graphs, native snapshots, socket behavior, sanitizers and mutations. The fourth checks only the concurrent queue. The last adds a live comparison and requires `erl` and `erlc`. A cold proof run can take several minutes. Set `CLEVER` to the CLI path if necessary.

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

For two native nodes, the [request and reply example](conformance/peer.clvr) runs the same transitions with a real [TCP adapter](src/transport.clvr). Establish one trusted stream per peer, associate it with a configured peer ID, call `Net.setNonBlock`, then create `stream(peer, handle)`. Drive `pump` with a positive byte budget on readiness and after freeing capacity. Interleave socket work with actor turns. The caller closes the socket when the session ends. The adapter retains a partial read and write offset, so keep the stream paired with its original node. Never call `sent` independently on a peer owned by a live stream.

## Semantic contract

The reference is the [Erlang process and signal model](https://www.erlang.org/doc/system/ref_man_processes.html). The following subset is deliberate.

| Operation | Observable behavior |
|---|---|
| `node(id, peers, session, limit)` | Static, one-based node IDs. The peer count includes the local node. Use the same fresh nonzero session, version and limit on every participant. Invalid configuration produces an inert node with no links. |
| `spawnActor` | Returns a session-scoped PID with a node number and a monotonically issued local serial. Zero signals failure. Exited serials are never reused within the session. |
| `send` | The source must be live and local. A message has a nonreserved U64 tag and a U64 value. A successful local send to an absent process is discarded. A successful remote send means queued locally. No delivery or execution acknowledgment is implied. |
| `arm` | Wait for any message, a specific tag or DOWN until an inclusive absolute deadline. NEVER disables the deadline. A second pending receive returns BLOCKED. |
| `armDown` | Wait for one nonzero monitor reference. Skip unrelated mail and notices. The notice may already be queued. |
| `nextWake` | Return the current tick for ready work, otherwise the earliest absolute receive deadline or NEVER. Recompute after any external input. |
| `demonitor` | Return true when a live watch was withdrawn. With flush enabled a false result may still remove a matching queued notice. An existing wait remains armed. |
| `step` | Round-robin over waiting actors. Match the oldest eligible message, preserving all skipped mail. An already available match wins over timeout. Returns IDLE when no receive can finish. |
| `advance` | Only the owner changes the node's integer host clock. Reject regressions and the reserved NEVER value. The host chooses when to advance. |
| `monitor` | Returns an observer-node reference or zero on refusal. A remote watch becomes effective when the peer accepts it. A dead target yields NOPROC. Each accepted watch reserves capacity for one terminal notice. A retiring remote watch still consumes a slot. |
| `stopActor` | Normal exit removes local mail and cancels outgoing watches. Surviving watchers receive DOWN with the matching reference after previously sent signals on that path. A late DOWN to an exited watcher is harmless. |
| `disconnect` | Terminal for this peer and session. Drop unsent frames, retain delivered mail and resolve remaining local watches once with DISCONNECTED. The remote actor may still be alive. Each endpoint observes connection loss independently. |

Every directed peer connection is FIFO. This is stronger than Erlang's ordering between a single sender and destination. Independent links and local sends can race. The application owns ordering across them. There is no global execution order, persistent replay, implicit reconnection or exactly-once guarantee after failure.

## Bounds and backpressure

The [node implementation](src/node.clvr) admits up to 256 nodes, 4,096 lifetime actor IDs per node and a limit of 1 through 4,096 with `peers × limit <= 8192`. These are engineering bounds for a correctness baseline. Actor and message buffers grow on demand. The program's total heap must accommodate all its nodes.

- Per-actor data capacity and per-peer outgoing data capacity are each `limit`. New data also stops when the shared local inbox reaches 65,536 entries. The inbox is scanned linearly.
- Active and retiring watches plus undelivered DOWN messages share `limit` slots. A withdrawn watch retains a remote slot until CANCELLED, DIED or local disconnect. If `monitor` returns zero at capacity, service the link and retry. Handle BLOCKED explicitly for sends.
- Each peer has separate control budgets. WATCH and CANCEL requests plus reserved cancellations use up to `3 × limit`. Installed remote observers and pending replies use up to `limit`. They share one FIFO with data.
- Control capacity allows exit while the data queue is full. Earlier data still precedes later control traffic. A permanently unread mailbox can stall its entire connection. A selective receiver waiting for a later frame behind a full queue can create an application deadlock. Bound outstanding sends and drain unmatched traffic or fail the session.
- The [version 2 wire codec](src/wire.clvr) encodes nine little-endian U64 words in 72 bytes. Fields are version, session, sequence, kind, source, destination, tag, value and monitor reference. Tags zero and U64 maximum mean ANY and DOWN. Never serialize addresses or native handles.
- Sequence numbers start at one. A blocked frame retains its place. A repeated accepted sequence is stale and never redelivered. Gaps and invalid frames fail the live connection. Virtual tests also inject malformed attempts directly at the admission boundary and check that rejection leaves the node unchanged.

**Upgrade both peers together.** Version 2 adds CANCELLED to settle remote cancellations. Version 1 frames are rejected. Start a fresh session after upgrading and configure identical limits. See the [deadlock trace and correction](verification.md#why-the-monitor-protocol-changed).

TCP tests bind to loopback. The adapter expects trusted peers and does not implement authentication, encryption, membership discovery or peer negotiation. The node state is single-owner. Shared-memory synchronization, supervision trees, linked exits, hot code loading, Erlang term matching and BEAM wire compatibility are outside this release.

## What the deterministic tests establish

The [verification matrix](verification.md) maps all 69 production functions to kernel claims and executable checks. The [native controller](conformance/runner.clvr) runs a prepared tape in a separate process. Python cannot select a delivery or advance a clock during execution. A [separate oracle](conformance/oracle.py) uses per-actor lists and directional queues.

| Evidence | Scope |
|---|---|
| [Concurrent ingress](ingress/README.md) | 27 additional kernel laws, 11,688 queue states and 45,546 cancellation states, native edge replays, memory checks, seeded schedules and multicore stress. |
| Core kernel proofs | 69 laws covering guarded arithmetic, sequence and credit conservation, receive decisions, scan progress, one concrete ordered exit and a complete single-reference monitor model. All ten legal monitor states and 29 state-changing edges have native witnesses. |
| [Finite graphs](conformance/graph.py) | Seven models with 4,394 states in total. Replay all 10,621 productive edges and 1,730 disabled or unchanged attempts. Check receive closure, withdrawal, drained terminals, control progress and bounded service for three continuously ready actors. |
| [Native campaigns](conformance/check.py) | 12,660 schedules and 203,225 steps with exact logical snapshots, interpreter contention and AddressSanitizer. Try `cross-cancel`, `retire`, `cut-ack`, `head-block`, `turn-0` or `seed-42`. |
| [Negative controls](conformance/mutations.py) | Nineteen compiled defects must finish normally and disagree with the expected trace. |
| [Socket tests](conformance/sockets.clvr) and [live adapter](conformance/live.py) | 147 socket pairs including every short frame length and byte budget. Two TCP processes exchange 64 fragmented requests and replies, then drain an ordered DOWN. |
| [Live BEAM comparison](beam-review.md) | 843 shared local cases. The custom wire protocol is independent of Erlang distribution. |

The graphs are exhaustive within their declared bounds. The tests assume single-owner access, a cooperative host and trusted peers. Unbounded liveness, compiler correctness and arbitrary application progress remain outside these checks.
