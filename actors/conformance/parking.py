"""Finite host contract for publishing external work to a single sleeping owner.

Two producers publish twice each. The actors themselves are never shared.
Each action is atomic in this sequentially consistent model.
"""
from collections import deque
from graphlib import TopologicalSorter
from typing import NamedTuple


class State(NamedTuple):
    phase: str = "poll"
    pcs: tuple = (0, 0)
    ready: int = 0
    handled: int = 0
    token: bool = False


def successors(s, fault):
    for producer, pc in enumerate(s.pcs):
        if pc == 4:
            continue
        pcs = list(s.pcs)
        pcs[producer] += 1
        dst = s._replace(pcs=tuple(pcs))
        if pc % 2 == int(fault == "notify-first"):
            bit = 1 << (producer * 2 + pc // 2)
            yield f"publish {producer}", dst._replace(ready=s.ready | bit)
        else:
            latch = s.phase == "asleep" or (s.phase in ("check", "park") and fault != "pulse")
            yield f"signal {producer}", dst._replace(token=s.token or latch)
    if s.phase == "poll":
        if s.ready:
            bit = s.ready & -s.ready
            yield "take", s._replace(ready=s.ready ^ bit, handled=s.handled | bit)
        elif s.handled != 15:
            yield "empty", s._replace(phase="register")
    elif s.phase == "register":
        yield "subscribe", s._replace(phase="park" if fault == "no-check" else "check")
    elif s.phase == "check":
        if s.ready:
            yield "retry", s._replace(phase="poll", token=False)
        else:
            yield "confirmed empty", s._replace(phase="park")
    elif s.token:
        yield "consume wake", s._replace(phase="poll", token=False)
    elif s.phase == "park":
        yield "sleep", s._replace(phase="asleep")


def explore(fault=None):
    initial = State()
    todo, seen = deque([(initial, ())]), {initial}
    edges = terminals = 0
    order = TopologicalSorter()
    while todo:
        s, path = todo.popleft()
        if s.ready & s.handled or (s.token and s.phase in ("poll", "register")):
            raise RuntimeError(f"host invariant {path}")
        # Account for every publication, including one awaiting its signal.
        published = sum(1 << (owner * 2 + index) for owner, pc in enumerate(s.pcs)
                        for index in range((pc + int(fault != "notify-first")) // 2))
        if (s.ready | s.handled) != published:
            raise RuntimeError(f"lost or invented work {path}")
        outgoing = list(successors(s, fault))
        if not outgoing:
            if s.handled != 15 or s.ready or s.pcs != (4, 4):
                return len(seen), edges, terminals, path
            terminals += 1
        for label, dst in outgoing:
            edges += 1
            order.add(dst, s)
            if dst not in seen:
                seen.add(dst)
                todo.append((dst, (*path, label)))
    # A terminal check alone cannot rule out an infinite productive cycle.
    if len(list(order.static_order())) != len(seen):
        raise RuntimeError("incomplete host graph")
    return len(seen), edges, terminals, None


def check_parking():
    states, edges, terminals, stuck = explore()
    if stuck or (states, edges, terminals) != (751, 1808, 1):
        raise RuntimeError(f"host wakeup failure {stuck}")
    for defect in ("notify-first", "pulse", "no-check"):
        if not explore(defect)[-1]:
            raise RuntimeError(f"missing parking witness for {defect}")
    print(f"Host model: {states} states, {edges} edges, {terminals} drained terminals, "
          "all three lost-wakeup defects detected")


if __name__ == "__main__":
    check_parking()
