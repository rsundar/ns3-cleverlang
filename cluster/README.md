# Phase 5 · Event processes on loopback

One CleverLang coordinator and one to eight independent CleverLang worker processes run the causal event engine on IPv4 loopback. Each worker advances its own production event queue and runs callbacks only for the contexts it owns. All participants start with the same program and placement. The coordinator keeps a mirror of queue metadata and assembles the global history. It never evaluates the callback rules. The [test executable](../tests/dst/process/main.clvr) runs the independent serial oracle only after the network session finishes.

## Run from the repository root

Use CleverLang 0.2.3, Clang, a POSIX host with Python 3.9+ and permission to open loopback sockets. The recording command expects a new directory.

```sh
python3 -B tests/dst/verify.py --processes --record /tmp/ns3-process-run
python3 -B tests/dst/verify.py --process-replay /tmp/ns3-process-run
python3 -B tests/dst/verify.py --process-bench
python3 -B tests/dst/verify.py --process-profile
```

The [Python supervisor](../tests/dst/process/check.py) starts native executables, supplies the configuration, measures resources and injects failures. Only the native processes execute simulation work. For each session the coordinator calls `listen(0)` on 127.0.0.1. Each worker connects to the assigned port on its own TCP connection. The order in which connections arrive does not define ownership.

## Protocol

```mermaid
sequenceDiagram
    participant A as Source worker
    participant C as Coordinator
    participant B as Destination worker
    A->>C: HELLO and HEAD
    B->>C: HELLO and HEAD
    loop Each nonempty wave
        C->>A: GRANTED at minimum tick
        C->>B: GRANTED at minimum tick
        A->>C: OBSERVED, child RECORDs, SEALED
        B->>C: OBSERVED and SEALED, or idle seal
        C->>B: MANIFEST then RECORDs
        B->>C: RECEIPT after staging
        C->>A: COMMITTED after all receipts
        C->>B: COMMITTED and ASSIGNED ranks
        A->>C: HEAD
        B->>C: HEAD
    end
    C->>A: STOP
    C->>B: STOP
    A->>C: STOPPED
    B->>C: STOPPED
```

The diagram shows one route. Every worker can be both sender and receiver. Local children also cross the barrier.

1. [coordinator.clvr](src/coordinator.clvr) validates each session, owner ID, reported head, completed count and ledger length. The [existing reductions](../distributed/src/hierarchy.clvr) run in the coordinator. It sends all grants before collecting any callbacks. It checks each observed rank against that owner's next eligible queue entry.
2. [worker.clvr](src/worker.clvr) uses [dispatchEvent](../distributed/src/waves.clvr) and [applyRule](../causal/src/program.clvr) on its own heap. Observations carry state before and after, the previous callback rank, visit, child count, depth and tick. Zero-delay children stay invisible until a later wave.
3. Both legs of each transfer use the [112-byte envelope](../distributed/src/envelope.clvr). The coordinator validates each child's source, parent, ordinal, destination, label, time and sequence. The destination stages a complete route in parent and ordinal order before acknowledging. The coordinator flushes all destinations before collecting receipts in link order. Each destination owes at most one receipt per source, up to eight in total. A pending slot stays open until the actual peer receipt passes validation.
4. After all settlements the coordinator commits and sends the new ledger length and assigned ranks. Each destination admits only its staged children in increasing rank order. Remote ranks occupy placeholder entries. Empty waves terminate only after the closed input has drained and every owner has confirmed shutdown.
5. [wire.clvr](src/wire.clvr) groups up to 292 whole frames (32,704 bytes) per connection in each direction. A full buffer or a protocol boundary triggers a flush. For example, a worker flushes its observations with `SEALED` and the coordinator flushes `COMMITTED` with the new ranks. The reader preserves leftover bytes across calls, including partial frames. A monotonic deadline bounds each flush and each wait for the missing bytes of a frame. Deadlines never advance simulation time. Control frames contain a separate version, operation, run, epoch, wave, owner and eight argument words. Misframing, stale messages, unexpected EOF, missing receipts and timeouts fail the session. The supervisor requires every process to report success.

## Test coverage and evidence

The [seven kernel laws](../tests/dst/process/laws.clvr) check byte progress, buffer bounds, grant order and monotonic registration. They cover arithmetic guards. The [finite equivalence proof](../acceptance/causal/Equivalence.lean) assumes complete, ordered commits. Native tests check those assumptions at the process boundary.

Each optimized and ASan/UBSan run exercises 12 workloads across widths 1 through 8. The suite compares every callback against the serial oracle and compares the rank-indexed observations across placements. It covers nine seeded graphs, same-tick feedback, a two-path join, empty input, idle owners and 7- and 11-byte fragments. A separate burst verifies 2,048 callbacks on each of two workers. The 13 failure cases cover EOF, truncated input, stale epoch and round, false empty heads, early seals, silence, missing shutdown confirmation, loss of either endpoint, corrupt or missing receipts, and a stalled receiver. The last case must observe an actual blocked write. Two additional checks exercise buffering. One withholds the first receipt until a second route arrives, acknowledges the second and truncates the first. Neither a commit nor a completed round is allowed. The other sends a complete `HELLO` with a partial `HEAD` and checks that no grant is issued. The supervisor kills only child processes created by the test.

The captured four-worker session uses graph seed 3. Its JSON report contains the resolved configuration, process IDs, callback counts, peak resident memory, timing, traffic, CleverLang version and source and trace hashes. Each binary file contains one process's completed sends. Each 128-byte record is a little-endian monotonic timestamp in nanoseconds, connection owner and the 112-byte message. All frames in a successful flush share its completion timestamp. Replay launches new processes and compares every channel and message in order, ignoring timestamps and PIDs. It cannot recreate the OS scheduling decisions.

## Loopback measurements

On arm64 macOS, the coordinator ran 32 pipelines with 1,024 roots and two child transfers per root. Each width had one warm-up and five timed runs. The timer starts after accepting all workers and ends after shutdown. It excludes process creation, tracing, profiling and the serial oracle. Each result passed the oracle. Timings are medians and speedups compare the same worker count against a fresh run of [d98173d](https://github.com/rsundar/ns3-cleverlang/commit/d98173df65b08e5d8055033be3dff4511821edc8).

### 24 waves of 128 callbacks

| Workers | Before ms | After ms | Before events/s | After events/s | Speedup | Peak sum MiB before → after | Payload bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 277.640 | 7.529 | 11,065 | 408,022 | 36.88× | 5.70 → 5.95 | 1,046,976 |
| 2 | 176.318 | 7.351 | 17,423 | 417,902 | 23.99× | 8.48 → 8.84 | 1,061,760 |
| 4 | 164.314 | 12.094 | 18,696 | 254,010 | 13.59× | 13.95 → 14.50 | 1,091,328 |
| 8 | 164.779 | 21.208 | 18,643 | 144,851 | 7.77× | 24.86 → 25.86 | 1,150,464 |

Memory is the median sum of per-process peak resident sizes, including the coordinator and its oracle. The peaks need not coincide. Application bytes count both directions once and stayed unchanged at each width.

### Why throughput plateaued at four workers

The [profiler](../tests/dst/process/profile_tcp.py) instruments a disposable copy of the generated C. Phase times exclude nested phases. Socket times measure the CleverLang send and timed receive APIs, including waits. They overlap the phase times. Worker times sum across concurrent processes. The table reports coordinator medians from separate profiling runs.

| Workers | Version | Total ms | Sends | Send ms | Reads | Read ms |
|---:|---|---:|---:|---:|---:|---:|
| 4 | d98173d | 163.805 | 4,356 | 97.388 | 5,384 | 63.668 |
| 8 | d98173d | 164.700 | 4,616 | 96.129 | 5,648 | 65.916 |
| 4 | Buffered | 12.751 | 260 | 4.317 | 260 | 7.416 |
| 8 | Buffered | 22.147 | 520 | 7.964 | 520 | 12.974 |

Originally each 112-byte frame required its own send and each route waited for a receipt before the next route could start. Going from four to eight workers saved 6.28 ms collecting callbacks. Receipt reads doubled from 64 to 128 and took an extra 6.23 ms. The outer loop handling heads, grants and shutdown also grew from 4.88 to 8.82 ms. The actual commit took under 0.2 ms at both widths.

In intermediate four-worker runs, batching up to 128 frames reduced the median to 15.99 ms. Allowing multiple routes to await receipts concurrently brought it to 12.15 ms. The final 292-frame limit fits one 128-callback wave with one child per callback and its seal in a single buffer. At four workers the coordinator used 94.7% fewer socket calls than the original.

### Three waves of 1,024 callbacks

The second benchmark places all roots at tick zero instead of spreading them over eight ticks. It keeps the same 3,072 callbacks and placement rule. These are measurements of the buffered implementation.

| Workers | Median ms | Events/s |
|---:|---:|---:|
| 1 | 3.111 | 987,464 |
| 2 | 3.152 | 974,619 |
| 4 | 3.975 | 772,830 |
| 8 | 9.784 | 313,982 |

Fewer barriers improve throughput at every width. With these inexpensive callbacks, one and two workers are close and both beat four or eight. In the 24-wave profile, doubling the workers from four to eight doubles the remaining coordinator socket calls from 520 to 1,040 while halving each worker's callbacks per wave. The coordinator still checks every owner at each barrier and maintains the queue mirror. These runs measure fixed work on a single host. Scaling with heavier callbacks or across machines remains untested.

## Scope

The current launcher is loopback-only and assumes trusted, identically configured peers. The harness uses a fresh listener and fixed test session IDs. Production use would need fresh run and epoch identities. The coordinator stores the complete history, and each owner reserves global rank slots, so per-process storage still grows with total registrations. The bound remains 65,536 registrations. A broken connection fails closed. No partial result counts as a completed run. Phase 4 virtual retransmissions do not implement TCP reconnection, durable recovery or rollback across processes. Cross-machine execution and measurement remain pending.
