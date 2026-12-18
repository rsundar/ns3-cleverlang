# Phase 5 · Event processes on loopback

One CleverLang coordinator and one to eight independent CleverLang worker processes run the causal event engine on IPv4 loopback. Each worker advances its own production event queue and runs callbacks only for the contexts it owns. All participants start with the same program and placement. The coordinator keeps a mirror of queue metadata and assembles the global history. It never evaluates the callback rules. The [test executable](../tests/dst/process/main.clvr) runs the independent serial oracle only after the network session finishes.

## Run from the repository root

Use CleverLang 0.2.3, Clang, a POSIX host with Python 3.9+ and permission to open loopback sockets. The recording command expects a new directory.

```sh
python3 -B tests/dst/verify.py --processes --record /tmp/ns3-process-run
python3 -B tests/dst/verify.py --process-replay /tmp/ns3-process-run
python3 -B tests/dst/verify.py --process-bench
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
3. Both legs of each transfer use the [112-byte envelope](../distributed/src/envelope.clvr). The coordinator validates each child's source, parent, ordinal, destination, label, time and sequence. The destination stages a complete route in parent and ordinal order before acknowledging. The coordinator validates the actual receipt against its pending control slot.
4. After all settlements the coordinator commits and sends the new ledger length and assigned ranks. Each destination admits only its staged children in increasing rank order. Remote ranks occupy placeholder entries. Empty waves terminate only after the closed input has drained and every owner has confirmed shutdown.
5. [wire.clvr](src/wire.clvr) uses fixed-size frames, nonblocking sends, readiness waits and a monotonic per-frame deadline. Deadlines never advance simulation time. Control frames contain a separate version, operation, run, epoch, wave, owner and eight argument words. Misframing, stale messages, unexpected EOF, missing receipts and timeouts fail the session. The supervisor requires every process to report success.

## Test coverage and evidence

The [five kernel laws](../tests/dst/process/laws.clvr) check byte progress and bounds, grant order and monotonic registration. They cover arithmetic guards. The [finite equivalence proof](../acceptance/causal/Equivalence.lean) assumes complete, ordered commits. Native tests check those assumptions at the process boundary.

Each optimized and ASan/UBSan run exercises 12 workloads across widths 1 through 8. The suite compares every callback against the serial oracle and compares the rank-indexed observations across placements. It covers nine seeded graphs, same-tick feedback, a two-path join, empty input, idle owners and 7- and 11-byte fragments. A separate burst verifies 2,048 callbacks on each of two workers. The 13 failure cases cover EOF, truncated input, stale epoch and round, false empty heads, early seals, silence, missing shutdown confirmation, loss of either endpoint, corrupt or missing receipts, and a stalled receiver. The last case must observe an actual blocked write. The supervisor kills only child processes created by the test.

The captured four-worker session uses graph seed 3. Its JSON report contains the resolved configuration, process IDs, callback counts, peak resident memory, timing, traffic, CleverLang version and source and trace hashes. Each binary file contains one process's completed sends. Each 128-byte record is a little-endian monotonic timestamp in nanoseconds, connection owner and the 112-byte message. Replay launches new processes and compares every channel and message in order, ignoring timestamps and PIDs. It cannot recreate the OS scheduling decisions.

## Loopback measurements

One arm64 macOS run used 32 pipelines, 1,024 roots, 3,072 callbacks and 24 waves. Each worker count had one warm-up and five measured runs. The baseline has a coordinator and one TCP worker. The timed interval starts after connection setup and ends after the shutdown handshake. It excludes serial checking, tracing and process creation. Memory is the median sum of per-process peak resident sizes over each full run, including the coordinator and its oracle. These peaks need not be simultaneous. Traffic counts application bytes in both directions once.

| Workers | Median ms | Events/s | Speedup | Sum of peaks MiB | TCP payload bytes |
|---:|---:|---:|---:|---:|---:|
| 1 | 278.337 | 11,037 | 1.00× | 5.73 | 1,046,976 |
| 2 | 176.929 | 17,363 | 1.57× | 8.47 | 1,061,760 |
| 4 | 162.783 | 18,872 | 1.71× | 14.16 | 1,091,328 |
| 8 | 165.330 | 18,581 | 1.68× | 25.08 | 1,150,464 |

Four and eight workers were close on this workload. The centralized queue mirror, serialized route collection and one frame per operation remain potential bottlenecks. These measurements do not establish performance on a cluster.

## Scope

The current launcher is loopback-only and assumes trusted, identically configured peers. The harness uses a fresh listener and fixed test session IDs. Production use would need fresh run and epoch identities. The coordinator stores the complete history, and each owner reserves global rank slots, so per-process storage still grows with total registrations. The bound remains 65,536 registrations. A broken connection fails closed. No partial result counts as a completed run. Phase 4 virtual retransmissions do not implement TCP reconnection, durable recovery or rollback across processes. Cross-machine execution and measurement remain pending.
