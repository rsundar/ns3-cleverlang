# Phase 2 • Single-worker deterministic runtime tests

Run from the repository root with Python 3.9+, CleverLang 0.2.3, Clang and nm. The Python baseline uses the standard library.

```sh
python3 -B tests/dst/verify.py --steps
python3 -B tests/dst/verify.py --scenario earlier
python3 -B tests/dst/verify.py --scenario seed-42
python3 -B tests/dst/verify.py --replay grid 36
./tests/verify.sh
```

The first command runs the Python reference, virtual worker, GIL stress test, sanitizer replay and all three virtual modes against the [Phase 1 serial corpus](../../../acceptance/dst/README.md). The full suite also checks the real blocking port, synchronization tests and CleverLang proof manifests.

## Time and execution

- **Model time** is the tick of the last successful dispatch. Only the [CleverLang transition](../../../runtime/driver.clvr) advances it. Admission, pause and blocked polls leave it unchanged.
- **Virtual host time** is a monotonic integer in nanoseconds in an isolated native process. It advances to a scripted input tick, or to the next deadline after a TIMED poll in corpus mode. A pause can advance host time while model time stands still.
- **Elapsed machine time** affects how long the test takes. The only wall-time limit in the runner is a watchdog for hung processes. It fails the run without supplying any clock value to the simulation.

[Python](baseline.py) generates the complete sequence before launching the worker. The native process reads a prepared file and writes its own transcript. No Python callback or thread chooses the next event, performs a timer wait or advances worker time. The independent Python heap predicts the transcript from the same input. [The verifier](check.py) runs it again alongside a busy Python thread, checks for identical bytes, checks the native binary for real clock and condition-wait imports, and repeats the scripts with ASan and UBSan. The contention test checks determinism. It makes no throughput guarantee about a busy host.

## Production boundary

The worker owns its queue, admission state, model clock and counters. The pure `workerStep` and the host adapter `hostStep` share the same commit function. The host inspects the head once, arbitrates under the mailbox mutex, samples hard jitter just before dispatch and delivers the callback after a successful commit. The production `ns3Drive` loop retains the blocking C API. A hard miss preserves the binding for cleanup. The [interrupted_worker law](../../../runtime/laws.clvr) proves one concrete sequence of grants, including a new earlier head, a pause and a deadline miss.

The [test host](host.c) compiles the same C port with an injected clock, explicit publisher role and nonblocking waits. [The test loop](runner.clvr) calls the same `hostStep` once per poll and observes the resulting state. Each poll may apply one control and one publication in that order. A full mailbox yields to the controller. The scripts model logical producers on one owner thread. Tests of real pthread scheduling, wakeups and races remain in [tests/sync](../../sync/verify.py).

## Coverage and replay

| Set | Scope |
|---|---|
| 9 focused cases | `admission`, `earlier`, `paused`, `boundary`, `miss`, `cleanup`, `bind`, `overflow`, `late-overflow` |
| 1,250 bounded prefixes | Every four-command sequence from five inputs at ticks 0, 0, 1 and 8 in default and realtime modes, followed by close. Replay with `prefix-0-0` through `prefix-1-624`. |
| 128 campaigns | `seed-0` through `seed-127`. Each has 96 generated commands, then enough polls for every accepted root and possible child to drain before shutdown. |
| 1,756 Phase 1 cases | Exact callbacks from default, virtual realtime and hard mode with zero jitter must all match the scan reference. |

The Python comparison checks 67,859 poll records across 1,387 scripts. Each row records the host tick, publication result, decision, model tick, registration and dispatch counts, admission flag, next tick and UID, delivered label, accepted count, releases and mailbox occupancy. A final row checks exit status and total releases including discarded bindings. A mismatch identifies the scenario, poll and first differing fields. The checker also has a negative control for a one-tick drift.

Publication codes are 0 skipped, 1 accepted, 2 full and 3 rejected. Decisions are 0 closed, 1 take, 2 dispatch, 3 park, 4 timed wait, 5 deadline missed and 6 exhausted. The largest unsigned 64-bit value represents an absent tick or delay. A script must close or return a terminal failure in at most 4,096 polls. Regression of virtual time, missing input and budget exhaustion fail the run.

These bounds cover one worker. The next phase needs explicit transport, coordination and independent worker state. No cluster scheduler is exercised here.
