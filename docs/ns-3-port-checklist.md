# ns-3 port checklist

Reviewed 19 December 2026 against ns-3 [7153eeda6](https://gitlab.com/nsnam/ns-3-dev/-/tree/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src). This inventory includes the local hierarchy changes on top of CleverLang commit `297efcd`.

**The event engine works. The first packet link is still ahead.** Of 42 upstream module directories with a `CMakeLists.txt`, `core` has a partial port and none has full module parity. The other 41 have no module implementation here. Modules vary widely in size, so these counts do not measure the fraction of engineering effort completed.

## Event interface

The [SimulatorImpl header](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/core/model/simulator-impl.h) declares 20 virtual operations, counting both stop overloads. The [CleverLang engine](../src/engine.clvr) has behavioral counterparts for 18. This comparison counts equivalent state fields, constants and predicates within one simulator lifetime. It does not establish API or binary compatibility, or parity across the [native host API](../runtime/port.h) and distributed modes.

| Status | Upstream operations | CleverLang counterpart |
|---|---|---|
| Implemented | `Schedule`, `ScheduleNow`, `ScheduleWithContext`, `ScheduleDestroy` | `schedule`, `scheduleNow`, `scheduleWithContext`, `scheduleDestroy` |
| Implemented | `Cancel`, `Remove`, `IsExpired`, `GetDelayLeft` | `cancel`, `remove`, inverse of `isPending`, `delayLeft` |
| Implemented | `Run`, `Stop()`, `Stop(delay)`, `IsFinished`, `Destroy` | `run`, `stop`, `stopAfter`, `finished`, `destroy` |
| Implemented | `Now`, `GetMaximumSimulationTime`, `GetContext`, `GetEventCount` | `now`, `MAX_TICK`, `context`, `processed` |
| Implemented | `PreEventHook` | `dispatchWithHook` and `runWithHook` |
| Partial | `SetScheduler` | `replaceScheduler` preserves pending work while rebuilding storage. Selecting another scheduler implementation is missing. |
| Open | `GetSystemId` | No simulator-level query. The upstream default returns zero. |

### Other core work

- [x] Stable tick and registration ordering, reusable event slots, cancellation versus removal and finalizer ordering. See the [event tests](../tests/event_model.clvr) and [heap tests](../tests/heap.clvr).
- [x] [Simulator lifetime](../src/facade.clvr), [timers, watchdog, Trickle transitions and garbage collection](../src/timers.clvr) within the [modeled boundaries](../acceptance/event_state_machines.md).
- [x] [Realtime pacing](../src/realtime.clvr), hard jitter limits, [pthread admission and callback ownership](../runtime/port.c).
- [ ] General time units and resolution, fixed-point arithmetic, seeded ns-3 random streams and distributions.
- [ ] Object lifecycle and aggregation, type registry, attributes, factories, configuration, names, generic callbacks, trace sources and logging.

## First network milestone

The production event queue orders callbacks by time. The [DST packet fixture](../acceptance/dst/README.md) simulates one occupied slot per destination. A reusable packet queue needs its own limits, counters, drops and ordering.

1. [ ] Implement packet identity, size, bytes, buffer copying and header/trailer serialization. Extend with tags and metadata. Port the [buffer](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/network/test/buffer-test.cc) and [packet](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/network/test/packet-test-suite.cc) tests.
2. [ ] Implement [Queue](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/network/utils/queue.h), packet and byte limits, FIFO DropTail, enqueue, dequeue, peek, remove, flush, statistics and drop traces. Reproduce the [three-packet overflow and FIFO test](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/network/test/drop-tail-queue-test-suite.cc).
3. [ ] Implement data rate and transmission time, node and device ownership, addresses, channel attachment and receive callbacks.
4. [ ] Implement point-to-point framing, busy/idle transitions, transmit completion, interframe gap, propagation delay and receive delivery. Reproduce [the upstream payload test](https://gitlab.com/nsnam/ns-3-dev/-/blob/7153eeda69d4ee23fe0359c27f27cec7927c4af5/src/point-to-point/test/point-to-point-test.cc).
5. [ ] Compare a two-node run against ns-3 for packet bytes, receive timestamps, queue occupancy and drops. Add a saturated sender and simultaneous arrival/departure cases to DST.

## Upstream module inventory

Each open item represents the remaining work for a whole module. The grouping is for planning. It does not imply a required implementation order.

### Event engine and shared infrastructure

- [ ] `core` — partial event implementation above

### Packets, queues and devices

- [ ] `network` — one-slot DST fixture only
- [ ] `point-to-point`
- [ ] `traffic-control`
- [ ] `csma`
- [ ] `bridge`
- [ ] `virtual-net-device`

### Internet protocols and applications

- [ ] `internet`
- [ ] `internet-apps`
- [ ] `applications`
- [ ] `sixlowpan`

### Routing

- [ ] `aodv`
- [ ] `dsdv`
- [ ] `dsr`
- [ ] `nix-vector-routing`
- [ ] `olsr`

### Physical environment and radio channels

- [ ] `antenna`
- [ ] `buildings`
- [ ] `energy`
- [ ] `mobility`
- [ ] `propagation`
- [ ] `spectrum`

### Wireless access technologies

- [ ] `lr-wpan`
- [ ] `lte`
- [ ] `mesh`
- [ ] `uan`
- [ ] `wifi`
- [ ] `zigbee`

### Topologies and helpers

- [ ] `brite`
- [ ] `csma-layout`
- [ ] `point-to-point-layout`
- [ ] `topology-read`

### Integration, emulation and parallel simulation

- [ ] `click`
- [ ] `fd-net-device`
- [ ] `mpi` — separate CleverLang distribution protocol exists
- [ ] `openflow`
- [ ] `tap-bridge`

### Configuration, measurements and visualization

- [ ] `config-store`
- [ ] `flow-monitor`
- [ ] `netanim`
- [ ] `stats`
- [ ] `visualizer`

## Additional infrastructure

These are project capabilities tracked separately from the upstream modules.

- [x] [Deterministic workload generation, serial oracle, state checking and replay](deterministic-simulation-testing.md).
- [x] [Causal event waves, bounded virtual fault recovery and serial equivalence](../distributed/README.md).
- [x] [Flat and hierarchical worker processes](../cluster/README.md) on loopback, with one to eight workers and up to 65,536 registrations per run.
- [ ] Multi-host validation, direct worker event delivery, distributed cancellation and recovery after a real process failure.

## Recheck

Run `tests/verify.sh` for the event, synchronization and DST checks. Run `python3 -B tests/dst/verify.py --processes` to isolate the process campaign. Use the pinned upstream revision for comparisons and update the inventory when that revision changes.
