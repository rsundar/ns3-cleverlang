# Event scheduler benchmarks

Compare with [upstream ns-3](#compare-with-upstream-ns-3) or [Erlang simulators](erlang/README.md), or run the local baseline below.

Run from the project root with CleverLang, Python 3 and Clang installed.

```sh
python3 bench/run.py --check
python3 bench/run.py --count 1000000 --repeat 5
```

The first command checks 72 runs against Python's `heapq`. The second also measures the CleverLang engine directly and through the public pthread library. Each sample runs in a fresh process. The timer covers creation, optional reservation, scheduling, callbacks, draining and cleanup. Peak resident memory includes the whole process. Compilation, process startup and the Python oracle are outside the timer.

## Choosing capacity

- When the working set is unknown, use `simulation()` or `ns3_create`. Buffers grow geometrically. The queues reuse their storage and the native callback table recycles retired slots.
- For a known peak, `simulationWithCapacity(1000000u64, 1000000u64)` reserves space for one million slots and one million out-of-order heap keys. For monotone batches the second argument can be zero. Both buffers can grow. The owner API uses the consuming program's heap budget. Put `@limits(heap = 2048 MiB)` after the imports for the same budget as this benchmark.
- From C, call `ns3_reserve(port, peak_pending)` before `ns3_run` and check its boolean result. It allocates the callback table and sets the initial capacity of the heap and two FIFO buffers. Reserve for peak simultaneous work, including local submissions. A chain with millions of callbacks can reuse one slot.
- The native driver allows 2 GiB of CleverLang heap, charged on demand. Its default pending limit is 33,554,432. With a hint, the driver computes a safe limit from the starting capacity and the space needed when buffers double. A hint can change that limit in either direction. Oversized reservations fail. Further admission at the limit returns `NS3_EXHAUSTED`. The 32-bit UID space still limits a lifetime to 4,294,967,292 registrations. Available physical memory can impose a lower limit.
- On this 64-bit build, the handle-based core needs 32 bytes per allocated slot plus 16 per allocated heap key. The native port holds 16 bytes per allocated key in its three buffers and 48 per allocated binding. A reservation sizes all three key buffers for the full peak. Include growth copies, extra capacity, retained handles, allocator overhead and application payloads in the memory plan. Capacity is retained until teardown.

## Historical local measurements before native profiling

These medians use five fresh processes per row, one million registrations, macOS arm64, CleverLang 0.2.3 and Apple Clang 21 with `-O2`. The baseline is the preceding indexed binary heap and native adapter with the same 2 GiB program budget. Its default 64 MiB limit could not complete the million-event batch. The comparison uses automatic growth on both sides. Reserved memory is shown separately.

| Workload | Old ns/reg | New ns/reg | Speedup | Old peak MiB | New peak MiB | Reserved peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| Shuffled batch | 449.47 | 175.99 | 2.55× | 106.80 | 58.64 | 47.16 |
| Increasing ticks | 134.43 | 12.81 | 10.49× | 99.83 | 32.98 | 31.88 |
| Same tick | 140.69 | 12.79 | 11.00× | 99.83 | 32.98 | 31.88 |
| Remove and cancel | 331.76 | 133.27 | 2.49× | 94.59 | 52.53 | 38.00 |
| Rolling queue | 165.57 | 110.52 | 1.50× | 7.09 | 5.05 | 4.38 |
| Single chain | 12.14 | 9.97 | 1.22× | 1.30 | 1.31 | 1.31 |
| Native shuffled batch | 548.45 | 280.42 | 1.96× | 160.27 | 104.48 | 92.95 |
| Native rolling queue | 202.81 | 147.20 | 1.38× | 10.66 | 8.11 | 7.39 |
| Native single chain | 44.87 | 36.36 | 1.23× | 1.30 | 1.31 | 1.31 |

Shuffled delays use a fixed multiplicative sequence modulo 1,000,003 after truncation to 32 bits. The mixed workload removes every fifth registration and cancels other registrations whose zero-based index is divisible by seven. The rolling queue starts with 65,536 entries and schedules a replacement on each callback until the count is reached. A chain has one pending event. Native measurements include an initial seeding callback, the host mutex, callback bindings and owner-local submissions. They exclude contention from external producers and the work of network protocols.

The delivery counts and order digests matched the baseline in all nine cases. Separate single runs with reservation processed five million shuffled events in 1.17 seconds through the core (230 MiB peak) and 1.69 seconds through the native library (459 MiB peak). Ten million same-tick events took 0.127 seconds through the core (307 MiB peak). Timings vary by host and load. The measured cases do not establish a universal speed ranking.

## Compare with upstream ns-3

Use Python 3, Git, tar, CMake, Ninja, Clang with C++23 support and CleverLang. The runner builds a clean archive of the requested ns-3 commit in a temporary directory. It leaves the checkout untouched. From the project root run

```sh
python3 bench/compare_ns3.py ../ns-3-dev \
  --revision 7153eeda69d4ee23fe0359c27f27cec7927c4af5 --repeat 5 --json /tmp/ns3-comparison.json
```

The primary workload comes from [ns-3's bench-scheduler](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/utils/bench-scheduler.cc). Seed the queue, replace one event on each of a million callbacks and stop on the next callback. Each delay comes from ns-3's exponential generator with mean 100 ns, truncated to whole nanoseconds. This keeps the number of pending events constant until the final callback. The simulator then destroys the remaining population. This tests repeated scheduling under load. It does not measure packet processing, PHY models, protocol stacks, realtime pacing or multiple publishers.

The runner makes two measurements.

1. **Unmodified upstream utility.** One warm-up and five runs in each scheduler process. The utility calls `Simulator::Destroy()` between runs, so the runner sets the global `SchedulerType` and calendar `Reverse` attribute as well as the utility's selection flags. This keeps the selected scheduler after warm-up. Median simulation times at the default population of 100,000 were 291 ms for Map, 232 ms for Heap, 226 ms for PriorityQueue and 160 ms for reverse Calendar.
2. **Matched comparison.** The [shared harness](upstream.cc) links the same ns-3 core, [CleverLang event loop](upstream.clvr) and native port into one binary. Each sample runs one engine in a fresh process. The runner discards one warm-up per case and engine and rotates execution order. It pairs RNG streams 0 through 4 across all engines. Every callback records its tick and registration label in the same 64-bit digest. The runner rejects mismatched counts, final ticks or digests. Unlike the upstream utility, this harness carries a label, observes every tick and starts with a fresh allocator for every measured run. Use only the matched rows for speed ratios.

Loop time starts after seeding and ends in the final measured callback. The port queues a zero-tick marker ahead of the population to start timing after admission. Total time includes construction, seeding, execution and cleanup. Peak RSS includes the whole process and the linked libraries. No engine receives a capacity hint. Both implementations use Clang 21 with `-O2` on macOS arm64. The ns-3 core uses the Release profile with logging and assertions off. The CleverLang build uses 0.2.3 with its usual runtime checks.

### Matched steady-state results

Median loop times in milliseconds for one million replacements. Total time and peak RSS in the last two columns use the default 100,000-event population. All 150 paired callback counts, final ticks and order digests matched the [previous run](ns3-before-native.json). See the [new samples](ns3-results.json) for each stream.

| Engine | 1k pending | 100k pending | 1M pending | 100k total ms | 100k peak MiB |
|---|---:|---:|---:|---:|---:|
| ns-3 Map (default) | 173.62 | 247.40 | 323.66 | 279.42 | 14.48 |
| ns-3 Heap | 133.67 | 196.34 | 261.60 | 227.60 | 13.73 |
| ns-3 PriorityQueue | 122.07 | 188.19 | 252.85 | 217.59 | 13.73 |
| ns-3 Calendar (reverse) | 96.15 | 126.49 | 189.69 | 159.14 | 16.92 |
| CleverLang core | 63.80 | 87.92 | 130.06 | 91.47 | 8.53 |
| CleverLang native port | 89.98 | 112.19 | 180.13 | 116.64 | 10.02 |

### Million-event populations

End-to-end milliseconds for one million events initially pending. The exponential case schedules one million replacements. The other two drain a fixed batch. Peak RSS is for the exponential case.

| Engine | Exponential | Shuffled batch | Same-tick batch | Exponential peak MiB |
|---|---:|---:|---:|---:|
| ns-3 Map (default) | 699.37 | 399.79 | 382.03 | 113.58 |
| ns-3 Heap | 638.40 | 391.04 | 259.21 | 99.23 |
| ns-3 PriorityQueue | 599.10 | 350.03 | 238.00 | 99.22 |
| ns-3 Calendar (reverse) | 511.30 | 2009.15 | 1564.85 | 101.67 |
| CleverLang core | 165.08 | 112.18 | 13.38 | 59.53 |
| CleverLang native port | 224.24 | 163.18 | 37.42 | 64.97 |

### Native profile and optimization

For the profile, the native port ran the exponential workload with 20 million replacements on stream 0. The before and after traces agreed at both populations. The timing tables use the standard one million replacements. A separate diagnostic build sampled the interrupted instruction address using a 103-microsecond interval timer on macOS arm64. The handler recorded addresses only. Symbol lookup ran after the workload. The reported benchmarks above used uninstrumented release builds. Sampling percentages describe where execution was observed, including stalls, and do not measure cache misses directly.

| Pending | Before loop ms | After loop ms | Before peak MiB | After peak MiB |
|---|---:|---:|---:|---:|
| 1,000 | 124.91 | 89.98 | 2.55 | 2.38 |
| 100,000 | 172.24 | 112.19 | 13.22 | 10.02 |
| 1,000,000 | 339.39 | 180.13 | 105.42 | 64.97 |

Before optimization, heap removal accounted for 22,466 of 37,821 samples at 100k pending and 49,020 of 74,373 at 1M. At 1M, lock and unlock together accounted for 2,042 samples. Separate experiments showed that omitting inverse-index writes alone did not improve the million-event run. The large improvement came from reducing the data touched on dispatch and changing the child selection loop.

- The port keeps the 16-byte ordering key and callback index. Existing native APIs never expose a removable event handle, so it no longer duplicates the handle ledger. Two reusable FIFO buffers swap as the older one drains.
- A worker publishes its request directly into the mailbox. Only the simulation owner manipulates the binding table while running. The owner prefetches the binding at dispatch commitment so heap repair can overlap the fetch. The mutex still serializes publication, pause, close and dispatch decisions.
- Both engines use a three-round minimum over eight children. Each comparison preserves all 64 tick bits and 32 UID bits. The low 32 bits carry the winning sibling offset. Partial groups use a bounded scan. Two verified bit-vector laws check ordering and offset recovery.

A second diagnostic pass compared intermediate builds over five paired streams. The table is useful for attributing changes within that pass. It ran alongside verification and its timing differs from the isolated release comparison above.

| Diagnostic build | 100k pending, loop ms | 1M pending, loop ms |
|---|---:|---:|
| Original port | 180.39 | 361.65 |
| Compact key queue, original callback table | 163.88 | 288.62 |
| Owner-only callback table, prefetch and scalar child scan | 161.93 | 238.22 |
| Final design with prefetch disabled | 116.09 | 194.35 |
| Final design | 115.64 | 192.85 |

The last two rows suggest that prefetch alone made little difference. After optimization, 12,368 of 41,378 instruction samples at one million pending fell in `ns3_wait_next`, which checks the mailbox, decides admission and commits dispatch. This workload uses no competing publisher, so those samples cannot be attributed to lock contention. The compiler inlined the new heap removal into the driver, which prevents a direct comparison by function name.

In the isolated runs, the one-million-pending gap between the port and core shrank from 165.07 ms to 50.07 ms per million replacements. The native path still pays for the submission and dispatch decisions, callback bindings, indirect calls and payload ownership. These timings exercise owner-local submissions. They do not characterize contention from external publishers.

### Phase 2 worker refactor

The [Phase 2 samples](ns3-phase2.json) use the same pinned upstream revision, cases and five paired streams as the [previous run](ns3-results.json). All 150 callback counts, final ticks and order digests matched. This measures the production pthread port. The Python verifier and virtual clocks are absent from the timed process.

| Pending | Previous port ms | Phase 2 port ms | Phase 2 peak MiB | ns-3 Map ms | ns-3 reverse Calendar ms |
|---|---:|---:|---:|---:|---:|
| 1,000 | 89.98 | 89.99 | 2.41 | 168.13 | 96.87 |
| 100,000 | 112.19 | 112.45 | 10.05 | 245.91 | 123.56 |
| 1,000,000 | 180.13 | 180.94 | 64.97 | 322.25 | 188.93 |

Median loop times for one million replacements differed by less than 0.5% from the previous port measurements at each population. These separate measurements cannot distinguish a small change from host variability.
