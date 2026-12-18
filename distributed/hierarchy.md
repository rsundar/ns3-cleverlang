# Hierarchical wave synchronization

The virtual coordinator uses three binary reductions. The root can decide whether to grant time, open transfers or commit a wave by reading a single complete summary. Payloads still travel directly between workers. The coordinator still owns global registration ranks and staged admission.

## Rules derived from Sim-Diasca

Reviewed EDF-Lab's [Sim-Diasca at 62f7025](https://github.com/EDF-Lab/Sim-Diasca/tree/62f7025e93e41e2169e70ea20bf2cf7e205583dc). A *diasca* is a scheduling substep within one simulation tick. Our round number increases across all ticks, so two rounds at the same tick remain distinguishable.

| Source behavior | Invariant in our implementation |
| --- | --- |
| [Track the exact set of awaited managers](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L2770-L2816) and [check the count against membership](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L6633-L6671) | Every real leaf contributes once, even if idle. Each manager records left and right independently. A duplicate cannot stand in for a missing sibling. Session and round checks run on every delivery. |
| [Merge next actions](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L4640-L4665) and [include the local agenda](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L6283-L6324) | All queues belong to leaves. A complete manager forwards the minimum of both subtrees. EMPTY is the identity. A head at the current tick wins over every later deadline. |
| [Wait for the last message acknowledgement](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_Actor.erl#L2442-L2478) | We batch by source and destination. A source owes one receipt per nonempty route. It settles only after sealing and receiving every distinct receipt. A complete manifest and all records are prerequisites for a receipt. |
| [A child reports completion upward and only the root advances or stops](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_TimeManager.erl#L6102-L6200) | A partial subtree cannot grant, start exchange, commit or drain. Only a complete empty head reduction with the ledger fully retired can terminate. |

Sim-Diasca can [sort messages by content](https://github.com/EDF-Lab/Sim-Diasca/blob/62f7025e93e41e2169e70ea20bf2cf7e205583dc/sim-diasca/src/core/services/scheduling/class_Actor.erl#L5279-L5331). We preserve the [ns-3 tie rule](https://www2.nsnam.org/docs/release/3.44/manual/html/events.html). Children enter the ledger in parent rank and emission order, including local children. A zero-delay child waits for the next wave at the same tick. This avoids [changing packet winners](../bench/erlang/README.md).

## Protocol

[Hierarchy code](src/hierarchy.clvr) numbers managers 1 through N−1 and workers N through 2N−1. Node i sends only to its parent floor(i/2). With one worker, the leaf is the root. Uneven trees contain no padding leaves. Each reduction uses 2N−2 upward deliveries, at most two directly into the root, with maximum depth ceil(log₂ N). Stamped storage uses 6N slots, including unused index zero for each tree. Advancing the round invalidates every old slot without a reset scan.

```mermaid
flowchart BT
    W0[Worker 0 · node 4] --> L[Manager 2]
    W1[Worker 1 · node 5] --> L
    W2[Worker 2 · node 6] --> R[Manager 3]
    W3[Worker 3 · node 7] --> R
    L --> Root[Root 1]
    R --> Root
```

| Tree | Leaf publication | Root decision |
| --- | --- | --- |
| HEADS | Sample the frozen local queue, including EMPTY. | [grantWave](src/waves.clvr) selects the minimum or checks for termination. |
| SEALS | All callbacks at the granted tick have finished and the outbox is frozen. | [beginTransfers](src/transfer.clvr) enables data and control traffic. |
| SETTLED | A sealed worker has no outgoing routes or has received its final receipt. | [commitWave](src/waves.clvr) checks the staged count against emissions and admits children before reopening reports. |

Settlement can propagate from idle workers while others are still running. The root also requires the EXCHANGING phase to commit. This separates completion of callbacks from completion of delivery without creating a circular wait.

By default, each publication immediately forwards every newly complete ancestor. To delay edges, set `s.deferred = true` before publication. Read `pendingSummary(s, gate, node)` and deliver with `deliverSummary(s, gate, message)`. Node zero means no summary is eligible. A parent validates the run ID, epoch, round, tick, gate, source and retained minimum before accepting either child. A rejected message leaves the tree unchanged. Drive delayed transfers explicitly using [the individual route actions](README.md#driving-the-protocol). The convenience exchange assumes eager summaries.

## Evidence and bounds

Run `python3 -B tests/dst/verify.py --waves`. The full DST entry point runs the same checks.

- The independent [acceptance model](../acceptance/dst/hierarchy.clvr) gives a worker three states, silent, published and delivered. Each two-worker branch has nine combinations plus the forwarded state. Two branches give 100 exact cuts. The CleverLang kernel checks reachability from zero, 260 strictly increasing edges and a unique terminal. Every nonterminal has a successor. This excludes a cycle or dead end in that finite graph.
- [Twelve kernel laws](../tests/dst/waves/hierarchy.clvr) check exact roster coverage for widths 1–8 and bit-vector properties of parent progress, child identity, mask completion, merge order, idle identity, same-tick priority, monotone time, empty cuts, barrier isolation and the final receipt. The [existing thirteen laws](../tests/dst/waves/laws.clvr) include session isolation, rank order and receipt prerequisites. The verifier regenerates and verifies all three proof manifests.
- [Runtime replay](../tests/dst/waves/tree_graph.clvr) takes a canonical prefix to each cut and exercises every enabled edge plus the terminal decision. It checks partial minima and child masks, attempts disabled actions, and tries to cross incomplete barriers. The head tree uses every assignment of current, future or idle for four workers. A seal graph and a settlement graph bring the total to 83 × 261 = 21,663 replays per build. The latter uses four real routes with prepared receipts.
- All 510 active subsets across widths 1–8 run through an empty cut or a wave at MAX_TICK and retirement. Focused cases cover forged and stale summaries, a repeated receipt with another route pending, and a zero-delay remote child beating future local work. The [two-worker transfer graph and serial placement matrix](README.md#verification) run against the same implementation.

The kernel proves the model and local laws. The native and ASan/UBSan executions check the mutable code. Each reduction is explored separately. The suite does not enumerate the full product of all three trees with arbitrary data traffic. Liveness requires eventual service and delivery. A missing summary blocks progress. The tree is virtual in one process, with shared access to retained summaries. The actor adapter carries event traffic, while tree edges use the virtual host. The [Phase 4 fault suite](recovery.md) adds bounded retries and a combined two-worker graph. Multi-host scaling remains untested.
