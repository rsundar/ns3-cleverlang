# Embedding the actor package

Copy this directory as a unit. The deployable library consists of [clever.toml](clever.toml) and [src](src). Nothing in production imports test code, Erlang, Python, a simulator or a particular event loop. For concurrent submission, also retain [ingress](ingress/README.md) as a nested package. Keep [conformance](conformance), [example](example), [verify.py](verify.py) and the Markdown files for development. [otp_audit.py](otp_audit.py) checks the optional upstream comparison. The package has no dependency on a specific parent path.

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

Use the optional [concurrent ingress package](ingress/README.md) for mail and logical clock ticks. Other workers share the handle and leave the actor node and streams private to their owner.

```mermaid
flowchart LR
    P[Producer tasks] -->|publish or closeIngress| G[Locked FIFO]
    G -->|claim one wake| B[Buffered channel]
    B -->|resume| O[Owner task]
    O -->|pollIngress or awaitIngress| G
    O -->|applyPost| N[Private Node]
```

The locked take combines the empty check and registration. A producer copies a record or seals the gate before signalling. A wake survives the gap between registration and suspension. The owner consumes it before taking again. Close allows queued records to drain. Keep a BLOCKED record for retry. Only park when no local work remains and the host has arranged a wake for any pending deadline or I/O.

[parking.py](conformance/parking.py) retains the original split-registration model and three counterexamples. The [production protocol checks](ingress/README.md#verification) cover atomic registration, delayed notifications, concurrent close, slot reuse and the same three failure windows. The lock and channel provide synchronization. Use [one-shot requests](ingress/README.md#cancelling-a-producer) to withdraw before dispatch or detach after a worker starts. Only a protected worker may assume the obligation to signal.

## Gates before integration into a parallel language runtime

| Proposed change | State and counterexample required before adoption |
|---|---|
| Worker failure | If a future host can kill protected workers, recover a committed wake after worker loss without a second notification. |
| Preemption or migration | Ready, claimed, running, yielded and exiting states need one execution owner and a generation. Test a stale worker resuming after migration and an exit racing a requeue. |
| Nontrivial payloads | Pick copy, move or immutable sharing before exposing the type. Account for payload bytes through partial transmission, refused admission, selective erase and disconnect. |
| PID reuse and recovery | Include incarnation in each address and frame. Race delayed messages and terminal replies from an old session against a new actor in the same slot. |
| Links and failure handling | Model symmetric links separately from watches. Include trapping, abnormal termination, relink before old acknowledgement, partitions and supervision decisions. |
| Autonomous timers | Identify each timer and generation, arbitrate cancel versus expiry, and prove no stale timeout completes a later wait. |
| Cluster operation | Add peer negotiation, authentication, bounded ingress and an explicit failure detector. Check asymmetric partitions and upgrades on separate hosts. Replication, agreement and global termination need application protocols. |
