# Concurrent actor ingress

[ingress.clvr](src/ingress.clvr) lets many CleverLang tasks submit fixed-size records to **one owner**. Only that owner may access the node, actor buffers and streams. The queue has a fixed allocation, one short lock per gate operation, and one buffered wake token. No task waits for space under the lock. The actor core has no dependency on this package.

To embed it, keep this directory next to the parent's `src` and `clever.toml`. See the [test manifest](tests/clever.toml) for path imports and [owner](tests/probe.clvr) for a complete caller with mailbox backpressure and a deadline.

| Caller | Contract |
|---|---|
| Host | Create `openIngress(cap)` with 1–65,536 slots. Invalid sizes create an empty sealed queue. Borrow the same handle in all tasks. Join them before teardown. |
| Producer | `publish(q, mail(src,dst,tag,value))` or `publish(q, tickPost(tick))` returns POSTED for a copied record. FULL leaves ownership with the producer. Retry later or reject explicitly. SEALED is permanent. |
| Owner | `pollIngress(q,out)` returns POSTED, VACANT or SEALED. `awaitIngress(q,out)` suspends on empty and returns POSTED or SEALED. Only POSTED replaces `out`. Never overlap two reads, even a poll and a suspended wait. |
| Owner | `applyPost(node,out)` returns an actor status. On BLOCKED keep the record, service the blocking resource and retry it before consuming another record. On INVALID or OFFLINE apply the host's error policy. Admission promises no actor-level delivery. |
| Any task | `closeIngress(q)` returns POSTED to the first closer and SEALED to subsequent callers. Previously accepted records drain in FIFO order. A protected worker may still be completing a wake after close returns. |

The queue serializes successful offers under its lock. Concurrent producers have no predetermined order. Log that order for deterministic replay. A timed host needs an independent clock producer. Submit monotone ticks and explicitly handle FULL. A tick changes logical time only when the owner applies it. A matching message admitted before the next actor turn can win at the deadline. Wait only when there is no runnable actor or pending local work and every external wake source can reach the owner. A blocked head can delay a queued tick. Applications needing independent deadline service must arrange it separately. This package does not poll sockets or run an autonomous clock.

## Cancelling a producer

Use [request.clvr](src/request.clvr) for a cancellable post or close. Create one `postRequest(p)` or `closeRequest()` per operation. The host keeps the queue and request alive and dispatches in a scope that outlives the producer. Pass both objects by shared borrow. Assigning an existing request by value can copy its locked state and break the single-start guarantee.

```clvr
// q is the host's Ingress, p is the post.
val req = postRequest(p)
scope {
  spawn { dispatch(q,req) }
  spawn { cancelRequest(req) }
}
val finalStatus = requestStatus(req)
```

A receipt lock orders the start, cancellation and final result. It is never held during a queue operation or channel send. The worker claims the request **before** checking the gate. This claim decides whether cancellation can prevent the attempt. The later gate operation decides FIFO order, capacity and closure.

| Result of `cancelRequest(req)` | What the caller can rely on |
|---|---|
| CANCELLED_REQUEST | Withdrawal won before the worker started. No queue mutation or wake. Cancelling a close leaves the queue open unless another closer succeeds. |
| DETACHED | The worker already started. The producer can leave. The worker still attempts the operation and completes any wake. Read the final result after joining the dispatch task. Retrying now could duplicate a post. |
| POSTED, FULL or SEALED | The worker finished and its result is permanent. Only POSTED means the operation succeeded. Use a fresh request to retry FULL. |

Repeated cancellation cannot undo a result. A competing `dispatch` on the same request observes the current status, possibly RUNNING or DETACHED, without a second admission. An owner may consume a record before the worker records POSTED. Request cancellation is independent of actor monitors and of removing a message after delivery.

## Why the owner cannot miss a wake

```mermaid
stateDiagram-v2
    [*] --> Active
    Active --> Active: copy head or observe vacancy
    Active --> Armed: open and empty under gate lock
    Armed --> Owed: first accepted offer or close
    Owed --> Sent: protected worker sends after unlock
    Sent --> Recheck: owner receives token
    Recheck --> Active: copy head
    Recheck --> Done: sealed and empty
    Active --> Done: sealed and empty
```

Observing empty and registering form one locked operation. Ordinary `publish` and `closeIngress` still complete directly when no wake is required. If the owner is registered, the fast path returns an internal DEFER **without changing anything**. A structured child then retries the entire operation. If the producer leaves before delegation, no work has been accepted and the registration is still available. If a competitor wins first, the worker sees the updated capacity and closure.

Only a protected worker may clear a registration. It publishes the record or seals the queue, unlocks, then sends exactly one buffered token. No cancellation test or user callback intervenes. The owner consumes that token before registering again. A late cancellation only changes the receipt. No competing sender or timeout is needed to repair the wake.

Keep the gate, receipt fields, protected-task flag and split operations internal. Tests use them to pause at precise boundaries. This is cooperative cancellation under CleverLang structured scopes. The host must join the workers and maintain the lifetime of borrowed handles. Killing a worker or the executor itself between unlocking and sending is outside this protocol. Progress also assumes eventual scheduling, lock service and reliable channel operations. An idle open queue may wait indefinitely.

## Verification

Run `python3 -B actors/verify.py --ingress` from the repository root with CleverLang 0.2.3, Python 3.9+ and Clang with AddressSanitizer, UndefinedBehaviorSanitizer and ThreadSanitizer. The full actor and DST checks include this suite. The [runner](verify.py) builds an isolated package, imposes process timeouts and rejects incomplete proof manifests.

* [27 kernel laws](tests/laws.clvr) check the pure production decisions and an inductive phase invariant for every supported capacity. They cover initial state, exact refusal, unique wake ownership, transitions through recheck, drain before stop, index bounds, non-overwrite, FIFO shift, protected delegation, one-shot claims, cancellation arbitration and immutable results. The kernel does not reason directly about the compiler, mutable buffers or executor.
* The [independent explorer](explore.py) visits every reachable state for two producers making two attempts each, two independent one-shot closers and one owner. An attempt can succeed, hit capacity or follow closure. Notification is a separate action owned by the claimant. The owner can poll, wait, reach sleep before the signal, consume an early or late token and recheck. A vacant poll is replayed as a self-loop. Removing only such stutters leaves a DAG with drained terminals. Dropping a signal, losing an early pulse and discarding work on close all violate the model.
* [Native replay](tests/main.clvr) uses one shortest prefix per state plus every outgoing edge. Identical projected tapes share a run. Each tape records gate results and record identities, then seals and drains the remaining FIFO. The sleep boundary is a scheduling marker here. Actual task suspension is exercised separately in [probe.clvr](tests/probe.clvr).
* [Memory checks](tests/memory.clvr) track read and write histories for each slot and metadata location on each replay. The only ordering edges are program order and lock release/acquire. Four controls remove acquire, remove release, publish outside the lock or copy outside the lock. The generated native executor and application also run together under sanitizers.
* Ten seeded campaigns run 256 schedules each. Three broken parking sequences and two abandoned-notification cases must report a deadlock specifically. The native stress program pauses a notifier across a competing publication and closure, wraps the maximum ring, hands off the same slot 10,000 times, and races four senders against draining and shutdown with 1, 4 and 16 executor threads.

| Slots | States | Transitions including polls | Drained terminals | Distinct native tapes |
|---:|---:|---:|---:|---:|
| 1 | 2,714 | 7,488 | 25 | 4,693 |
| 2 | 2,920 | 8,034 | 21 | 5,039 |
| 3 | 3,006 | 8,168 | 19 | 5,103 |
| 4 | 3,048 | 8,204 | 19 | 5,115 |
| Total | 11,688 | 31,894 | 84 | 19,950 |

### Cancellation graphs

[exhaust.clvr](tests/exhaust.clvr) builds two additional graphs entirely in CleverLang. Two posts and one close each race their own cancellation. An ordinary closer races them through both the fast and deferred paths, ensuring eventual shutdown. The owner can reach sleep on either side of notification. The scheduler splits start, gate admission, send, receipt completion, receive and recheck. Each enabled edge increases a checked rank. The explorer retains full state keys, rejects storage exhaustion and replays a shortest prefix plus each edge against the compiled receipt, queue and real channel. Each replay checks the remaining FIFO and registration. Duplicate starts are probed during replay. Idempotent calls are omitted from the progress graph.

| Slots | States | Native edge replays | Drained terminals |
|---:|---:|---:|---:|
| 1 | 23,943 | 110,619 | 36 |
| 2 | 21,603 | 100,215 | 30 |
| Total | 45,546 | 210,834 | 66 |

The graph must reject abandoned claims, double notifications, rollback after acceptance and registration loss during delegation. [cancellation.clvr](tests/cancellation.clvr) forces the old deadlock for both post and close, pauses the worker until the cancelling task has exited, and races two dispatches with two cancellation calls. The positive cases also run in the native sanitizer suite.

These are exhaustive finite graphs. Unbounded native schedules, weak-memory implementations of the underlying primitives, forced destruction of a protected worker, machine failure and arbitrary handler progress remain outside the proof.
