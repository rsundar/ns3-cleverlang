# Embedding the actor package

Copy this directory as a unit. The deployable library consists of [clever.toml](clever.toml) and [src](src). Nothing in production imports test code, Erlang, Python, a simulator or a particular event loop. Keep [conformance](conformance), [example](example), [verify.py](verify.py) and the Markdown files for development. [otp_audit.py](otp_audit.py) checks the optional upstream comparison. The package has no dependency on a specific parent path.

## Host boundary

```mermaid
flowchart LR
    Host["Application or language host"] -->|"arm / armDown, send, monitor, demonitor"| Owner["Single Node owner"]
    Clock["Monotone tick input"] -->|"advance"| Owner
    Owner -->|"step and nextWake"| Host
    Owner -->|"front"| Frame["Frame adapter"]
    Frame -->|"sent, acceptFrame, disconnect"| Owner
    Frame <--> Bytes["wire.clvr"]
    Bytes <--> Net["transport.clvr with Net"]
    Bytes <--> Other["Alternative host transport"]
```

The [consumer manifest](example/clever.toml) imports the parent package by path. In a separate project set that path to the location of the package. The [example](example/consumer.clvr) uses neither network nor clock capabilities. It shows that a data reply stays in the mailbox while a specific DOWN is selected. Run these commands from the package directory.

```sh
clever run example/consumer.clvr exchange --target c
clever check --effects example/consumer.clvr
clever wasm example/consumer.clvr --direct -o /tmp/actor-consumer.wasm
node example/smoke.mjs /tmp/actor-consumer.wasm
```

The optional WebAssembly check supplies throwing stubs for the backend's host imports. The exchange must complete without invoking them. CleverLang 0.2.3 reports a possible abort effect. This example establishes capability isolation for the exercised path. It supplies no no-abort guarantee.

### Owner loop

1. Construct a node with valid bounds, one fresh session shared by peers and identical credit limits. Keep its buffers private. PIDs and references are scoped to a session. The numeric reference also needs its owner's identity. Discard every stale handle on restart.
2. Advance the supplied monotone clock and apply a bounded batch of external inputs. Choose and record the order of simultaneous clock updates, frame admissions and turns. A match admitted before the turn wins over timeout.
3. Call `step` and dispatch exactly the returned continuation. `OK` carries the selected message. `TIMEOUT` identifies the PID and filter. The host must remember any outstanding reference in its continuation. Either result ends that wait. `IDLE` leaves it unchanged. Rearm explicitly.
4. Alternate runnable work, I/O and clock sampling. After consuming mail, retry a complete blocked frame even when the socket has no new bytes. After sending, schedule a write. `nextWake` only describes actor receives. It excludes I/O readiness and pending outbound work.
5. Use `nextWake` as an absolute deadline. A value equal to the current tick means run another turn. NEVER means no receive needs timed wakeup. An empty mailbox, inactivity or a future deadline is insufficient to declare global termination.

The public integration surface is the owner operations, result and signal fields, and transport operations below. The exposed buffers and helper functions are implementation details. The new `Actor.monitorRef` field changes the internal record layout. Consumers should create actors through `spawnActor` and recompile. Frame format stays at version 2.

### Transport ownership

For a reliable ordered channel, peek with `front`. A zero sequence means there is no head. Retain the frame across short writes. Call `sent` exactly once with its peer and sequence after the channel accepts the entire frame. After this point a local cut can still lose the message. On ingress, decode a complete frame before calling `acceptFrame`. Retry BLOCKED unchanged, consume OK or STALE, and treat GAP or INVALID as terminal protocol failures. On loss call `disconnect` once per endpoint and dispose of the stream. Never manipulate a head concurrently with `pump`.

The [default adapter](src/transport.clvr) owns partial byte offsets and consumes a caller-supplied nonblocking handle and Net capability. The caller closes it. An alternate host may use the frame API directly. The [deterministic runner](conformance/runner.clvr) uses atomic transfer in which sender removal follows receiver acceptance. This models a narrower channel than TCP.

## State machines and obligations

| Machine | Transitions and invariant | Evidence or limitation |
|---|---|---|
| Node and PID | Invalid construction gives zero links. Valid nodes append slots and permanently tombstone exited ones. PID zero is never assigned. | Bounds, stale ownership tests, exhaustion and monotone snapshots. No slot recycling. |
| Wait and wake | Unarmed → waiting → match or timeout → unarmed. Stop is terminal. At most one wait. A reference filter requires DOWN and a nonzero reference. | Receive graph, wake fold laws, every detailed snapshot and live probes. |
| Mailbox | Deliver or discard for absent PID. Refused ingress leaves sequence and queue intact. A match removes only the oldest eligible record. | Removal laws, shared inbox boundary, FIFO graph and per-PID byte comparison. |
| Dispatch | Each successful turn advances the cursor past the selected slot. IDLE preserves it. | Scan laws and three-ready-actor graph. Fair service assumes finite handlers and repeated turns. |
| Watch registration | A successful registration consumes one slot. A local target pairs both records immediately. A remote target has one pending, installed or returning obligation on an intact link. | Credit induction, exact multiset checks, crossed cancellation graphs. |
| Withdrawal | Active → retired → released remotely or active → released locally. A queued notice survives unless flushed, consumed or discarded on watcher exit. A second withdrawal cannot spend another credit. | Live cases, 29 abstract edges, withdrawal graph and seven disconnect stages. |
| Target exit | Drop its mail and waits, withdraw outgoing watches, notify remaining observers. A self-watch cannot deliver to the exited slot. | Exit shuffles, local and remote monitor tests, same reference from two owners. |
| Link | Configured → connected → disconnected. Issued and accepted sequences never regress. Refuse new remote sends after loss. Resolve active references once and release retirees silently. | Sequence laws and loss graph. No reconnect transition. |
| Framing | Each direction advances independently through byte offsets 0–72. A complete blocked read remains at 72. A successful write releases its head only at completion. | Fragment arithmetic, prefix EOF, wrong version, wrong session, gap and loopback tests. Arbitrary OS schedules are outside the graph. |
| Application | A completed receive returns control to host code. Stop, rearm and retry are explicit host decisions. | A selective filter may permanently block data behind a full FIFO. `head-block` demonstrates deadline recovery. |

See the [function-level evidence](verification.md) for exact bounds and the [OTP review](beam-review.md) for semantic differences.

## Parking a host

One owner is safe only when other workers publish through a separate ingress mechanism. No producer may mutate an actor, a node or a stream. A future threaded host needs the following ordering.

```mermaid
stateDiagram-v2
    [*] --> Poll
    Poll --> Poll: consume pending work
    Poll --> Register: empty
    Register --> Recheck: arm persistent notification
    Recheck --> Poll: work present
    Recheck --> Park: still empty
    Park --> Poll: notification already pending
    Park --> Sleep: atomically wait if no token
    Sleep --> Poll: token or deadline
```

Publish work before signalling. Subscribe before rechecking. A notification that arrives between a recheck and sleep must be retained. A pulse with no stored readiness can be lost. Consume the wake and recheck all input sources. Coalescing wakes is safe only if the consumer drains or rechecks pending work.

[parking.py](conformance/parking.py) closes the finite graph for a single owner and two producers with two publications each. Publication and signalling are separate actions. It checks conservation, disjoint pending and consumed sets, a unique drained terminal and absence of cycles. Three mutations produce dead ends. For example, without a recheck, the owner observes empty, producers publish and signal before registration, then the owner subscribes and sleeps with pending work. The model has no timeout rescue. It assumes atomic, sequentially consistent actions and a persistent token. It does not implement a queue or prove a weak-memory algorithm.

## Gates before integration into a parallel language runtime

| Proposed change | State and counterexample required before adoption |
|---|---|
| Cross-thread ingress | Transfer ownership once, prove publication visibility and safe slot reuse, force the three parking failures against the native host, and run race detection during shutdown. |
| Preemption or migration | Ready, claimed, running, yielded and exiting states need one execution owner and a generation. Test a stale worker resuming after migration and an exit racing a requeue. |
| Nontrivial payloads | Pick copy, move or immutable sharing before exposing the type. Account for payload bytes through partial transmission, refused admission, selective erase and disconnect. |
| PID reuse and recovery | Include incarnation in each address and frame. Race delayed messages and terminal replies from an old session against a new actor in the same slot. |
| Links and failure handling | Model symmetric links separately from watches. Include trapping, abnormal termination, relink before old acknowledgement, partitions and supervision decisions. |
| Autonomous timers | Identify each timer and generation, arbitrate cancel versus expiry, and prove no stale timeout completes a later wait. |
| Cluster operation | Add peer negotiation, authentication, bounded ingress and an explicit failure detector. Check asymmetric partitions and upgrades on separate hosts. Replication, agreement and global termination need application protocols. |
