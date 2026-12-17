# Erlang event scheduling and packet queues

**Keep registration order for simultaneous events.** In a one-slot packet queue, changing just the scheduler in Nsime changed which packets departed in 177 of 729 cases. For scaling, the useful idea from Sim-Diasca is hierarchical time coordination. Its message ordering rules would change our simulation results.

[Sim-Diasca](https://github.com/EDF-Lab/Sim-Diasca) is the distributed Erlang actor simulator used here to study time coordination. [Nsime](https://github.com/avras/nsime) is the Erlang network simulator modeled on ns-3 used to compare event queues and drop-tail behavior. The comparison covers the [Phase 3 implementation](../../distributed/README.md) at [b280486](https://github.com/rsundar/ns3-cleverlang/commit/b280486a691334f6471b12671eb3d25814a068c0). It excludes network protocols, link models and physical layers.

## Why event order changes packet loss

Send X at tick 2 with a delay of 8 and Y at tick 5 with a delay of 5. Both arrive at tick 10. The destination holds one packet until its departure callback runs. Even with zero service time, departure is a new event.

| Scheduler | Destination history at tick 10 | Departures |
| --- | --- | ---: |
| CleverLang serial and two virtual workers | Accept X, drop Y, depart X | 1 |
| Nsime serial with [orddict](https://github.com/avras/nsime/blob/fc5c164272aa649541bb3895d9f4bea34f45beec/src/nsime_orddict_scheduler.erl#L35-L76) | Accept X, drop Y, depart X | 1 |
| Nsime serial with default [gb_trees](https://github.com/avras/nsime/blob/fc5c164272aa649541bb3895d9f4bea34f45beec/src/nsime_gbtrees_scheduler.erl#L35-L89) | Accept Y, depart Y, accept X, depart X | 2 |

The [ns-3 event contract](https://www2.nsnam.org/docs/release/3.44/manual/html/events.html) breaks ties by increasing event ID. X's arrival was registered first. Its departure must wait behind Y's already registered arrival. Nsime's tree backend prepends to a list at each timestamp and takes the head. That lets both Y and its new departure jump ahead of X. The ordered dictionary appends to the list. Both use the same FIFO packet queue.

The grid varies each packet's start, flight time and service time independently over 0, 1 and 2 ticks. The comparison preserves destination observation order and checks the tick, packet identity and action for every arrival and departure.

| Nsime backend vs CleverLang serial | Identical traces | One extra departure | One fewer departure | Different sole winner |
| --- | ---: | ---: | ---: | ---: |
| gb_trees | 552 | 117 | 18 | 42 |
| orddict | 729 | 0 | 0 | 0 |

[main.clvr](main.clvr) validates the [serial execution](../../acceptance/dst/model.clvr) with the independent state checker. For each of the 729 inputs and the tick-10 example, it checks all eight placements of two senders and one destination on two virtual workers, in both worker traversal orders. All **11,680** [wave executions](../../tests/dst/waves/check.clvr) matched their serial per-context histories. This exhausts the specified grid and placements only. The Erlang comparison uses Nsime's serial public API and real drop-tail queue. No upstream C++ ns-3 run is included here.

## How the engines differ

| Concern | CleverLang | Nsime | Sim-Diasca |
| --- | --- | --- | --- |
| Future work | [Core](../../src/engine.clvr) uses a FIFO fast path and indexed eight-way heap. Each virtual worker has a [local event queue](../../runtime/driver.clvr). | [Local simulator server](https://github.com/avras/nsime/blob/fc5c164272aa649541bb3895d9f4bea34f45beec/src/nsime_simulator.erl#L38-L96) owns timestamp buckets. Its parallel path gives the earliest batch to a process pool. | A [time manager agenda](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L105-L135) groups actors by scheduled tick. Multiple spontaneous wakeups for one actor at the same tick coalesce. |
| Same-tick children | [Waves](../../distributed/src/waves.clvr) freeze due work and stage children by parent rank and emission order for a later wave. | The serial loop immediately consults the chosen scheduler again. | [Actor messages](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_Actor.erl#L3330-L3350) target the next substep, called a diasca. Message order is configurable. |
| Time advance | A flat coordinator collects every head, grants the minimum tick and waits for seals and [route receipts](../../distributed/src/transfer.clvr) before the next round. | One local clock. The parallel entry point provides no equivalent cross-host completion protocol. | [Time managers](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L6102-L6319) aggregate completion and proposals up a tree. Another diasca at this tick takes precedence over a jump to the earliest future tick. |
| Packet queue | The test workload has one occupied slot per destination. A general configurable packet queue is still missing. | [Drop-tail FIFO](https://github.com/avras/nsime/blob/fc5c164272aa649541bb3895d9f4bea34f45beec/src/nsime_droptail_queue.erl#L40-L108) supports targeted drops and packet and byte accounting. Admission checks the packet limit only. | The generic actor agenda and mailbox have no packet admission policy. A model must supply it. |

Two more checks in [event_probe.erl](event_probe.erl) show where an adapter would need care.

- **Cancellation.** The CleverLang core cancels tick 10 and removes tick 20. No callback runs, one entry is processed and time ends at 10. [Nsime cancellation](https://github.com/avras/nsime/blob/fc5c164272aa649541bb3895d9f4bea34f45beec/src/nsime_simulator.erl#L127-L146) removes the only event at tick 10 and time stays at 0. Phase 3 has no cross-owner event cancellation.
- **Reproducible ordering.** We executed two isolated Sim-Diasca helpers. The [agenda](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_Actor.erl#L4103-L4137) reduced spontaneous ticks `[10,5,10]` to `[5,10]`. Distinct messages remain distinct. For one sender, [reordering](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_Actor.erl#L5279-L5331) kept `[20,10]` in unordered mode and produced `[10,20]` in constant arbitrary order. This deterministic sort uses message content before sender identity. The seeded permutation branch and full distributed deployment were outside the probe.

## Local scheduler timings

Median milliseconds for 65,536 events on macOS arm64, CleverLang 0.2.3, Apple Clang 21 and Erlang/OTP 29 with one scheduler and **JIT disabled**. See [raw samples and tool versions](results.json).

| Workload | Nsime gb_trees | CleverLang core | CleverLang pthread port |
| --- | ---: | ---: | ---: |
| Shuffled distinct ticks | 95.755 | 5.981 | 5.406 |
| Increasing distinct ticks | 162.951 | 0.864 | — |
| Causal chain, one pending event | 16.023 | 0.633 | 2.103 |

One warm-up precedes five samples. Batch workloads insert all events before draining. The chain inserts each successor during drain. Each timed run checks a delivery count and rolling 32-bit digest of labels and ticks against the [Python heap oracle](../run.py). The batches avoid timestamp ties so the schedulers perform equivalent logical work.

Timing includes queue creation, insertion, drain and checksum. Nsime uses real event records and calls the scheduler directly, bypassing server calls and application dispatch. CleverLang uses [the existing benchmark](../events.clvr) with automatic growth. The [native port](../measure.c) uses a bootstrap callback and supports the shuffled delay function only. Erlang samples share a VM and run garbage collection before timing. CleverLang samples use fresh processes. Startup and compilation are excluded. These results cannot establish cluster performance, packet throughput or performance on a JIT-enabled BEAM.

## Reproduce

Run from the project root with Git, Python 3, CleverLang, Clang, `erl` and `erlc` on PATH. Existing clones work if they include both revisions pinned in [compare.py](compare.py).

```sh
sources=$(mktemp -d)
git clone https://github.com/avras/nsime.git "$sources/nsime"
git clone https://github.com/EDF-Lab/Sim-Diasca.git "$sources/sim"
python3 -B bench/erlang/compare.py "$sources/nsime" "$sources/sim" > "$sources/results.json"
cat "$sources/results.json"
```

The runner reads pinned blobs with `git show`, qualifies the legacy Erlang types `queue()` and `gb_tree()` in temporary headers for OTP 29 and compiles the two Sim-Diasca functions from the pinned source. It leaves both clones unchanged. The JSON fixture lists CleverLang, gb_trees and orddict in that order. Read each integer in groups of three digits from the right, padding the first group with zeros. Each group encodes ten times the tick plus action 1/2 for acceptance, 3/4 for drop or 5/6 for departure of X/Y respectively.

## What to try next

1. Prototype a tree reduction of worker minima and completion reports. Preserve rank assignment and every route receipt. Replay the same grid against the flat coordinator, including idle branches and delayed receipts, before measuring control traffic.
2. Extend the one-slot model to a FIFO with packet and byte limits. Check exact capacity, overflow, zero-delay service, simultaneous dequeue and arrival, and conservation of packets and bytes. Keep transport backpressure separate from simulated packet loss.
