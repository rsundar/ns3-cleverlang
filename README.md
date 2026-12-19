# ns3 rewrite

A CleverLang rewrite of the ns-3 event engine with a native pthread runtime.

The independent [distributed actor runtime](actors/README.md) implements a subset of BEAM messaging semantics in CleverLang. Run `python3 -B actors/verify.py` for its proofs, deterministic interleavings and two-process TCP test. Run `python3 -B actors/verify.py --ingress` to isolate the [concurrent owner queue and wakeup tests](actors/ingress/README.md). The full DST command also replays the serial callback corpus through actor mailboxes.

[Runtime architecture and BEAM checklist](architecture.md) · [Standalone integration](actors/integration.md) · [BEAM source review](actors/beam-review.md) · [Actor verification matrix](actors/verification.md) · [Agent handoff](architecture.md#handoff)

[Distributed event checklist](distributed/README.md) · Run `python3 -B tests/dst/verify.py --waves` for the single-process virtual scheduler, actor transfers, placement tests, [hierarchical synchronization](distributed/hierarchy.md) and the exhaustive two-worker transfer graph.

[Phase 4 fault campaigns](distributed/recovery.md) · Run `python3 -B tests/dst/verify.py --faults` for bounded recovery, failure detection and deterministic replay.

[Phase 4E causal event graphs](distributed/causality.md) · Run `python3 -B tests/dst/verify.py --causal` with Lean 4.34.0 for finite-chain equivalence, exhaustive bounded schedules and dependency checks.

[Causal DST stress campaign](distributed/causality.md#seeded-stress-and-native-replay) · Run `python3 -B tests/dst/verify.py --stress` to compare generated workloads across fault-injected virtual workers, actor delivery and the public pthread port. Add `--stress-tsan` for ThreadSanitizer.

[Phase 5 loopback processes](cluster/README.md) · Run `python3 -B tests/dst/verify.py --processes` for real worker processes, failure checks and serial equivalence. Use `--process-bench` to compare flat and [hierarchical coordination](cluster/README.md#hierarchical-coordination) at two wave sizes. Use `--process-profile` for root, manager and worker TCP timings.

## Event scheduler benchmarks

With **one million events pending**, the native runtime processed one million replacements in **180.13 ms**. That gives it **1.80× the throughput** of ns-3's default Map scheduler and **1.05×** that of reverse Calendar, the fastest ns-3 scheduler in this comparison.

| Engine | 1k pending (ms) | 100k pending (ms) | 1M pending (ms) | Peak RSS at 1M (MiB) |
|---|---:|---:|---:|---:|
| ns-3 Map (default) | 173.62 | 247.40 | 323.66 | 113.58 |
| ns-3 Heap | 133.67 | 196.34 | 261.60 | 99.23 |
| ns-3 PriorityQueue | 122.07 | 188.19 | 252.85 | 99.22 |
| ns-3 Calendar (reverse) | 96.15 | 126.49 | 189.69 | 101.67 |
| CleverLang core | 63.80 | 87.92 | 130.06 | 59.53 |
| CleverLang native runtime | 89.98 | 112.19 | 180.13 | 64.97 |

At one million pending events, optimizing the native runtime cut loop time from 339.39 to 180.13 ms and reduced peak memory by 38%, from 105.42 to 64.97 MiB.

Each callback schedules a replacement with an exponentially distributed delay averaging 100 ns. Times are medians of five runs on macOS arm64 with Apple Clang 21 and CleverLang 0.2.3. Timing excludes queue setup and teardown. Peak RSS covers the whole process. Callback counts, final ticks and delivery order digests matched across all six engines for each random stream.

This benchmark measures scheduling on the simulation thread. It excludes network protocol processing and contention from other threads submitting events.

[Reproduce the benchmark](bench/README.md#compare-with-upstream-ns-3) · [Native runtime profile](bench/README.md#native-profile-and-optimization) · [Raw samples](bench/ns3-results.json)
