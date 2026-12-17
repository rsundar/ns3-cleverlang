"""Finite actor interleavings. Replay every edge from a shortest prefix."""
from collections import deque
from copy import deepcopy
from dataclasses import dataclass

from .oracle import (A, B, Y, MAX, Model, apply, SPAWN, SEND, MOVE, MONITOR,
                     ARM, EXIT, STEP, OK, STALE, BUSY, IDLE, DOWN, NORMAL)


def state(n):
    # Include ordering inside each mailbox, registration and transport state.
    return (n.side, n.capacity, n.now, n.cursor, n.total, n.serial, n.issued,
            n.received, n.online, tuple((k, tuple(v)) for k, v in n.mail.items()),
            tuple(n.waits.items()), tuple(n.watches.items()),
            tuple(n.observers), tuple(n.out))


@dataclass
class Graph:
    states: int
    edges: int
    terminals: int
    disabled: int
    scripts: list


def explore():
    # Two FIFO messages, one concurrent local sender, normal exit and at
    # most one duplicate. Only productive actions count towards liveness.
    start = [(MONITOR, 2, B, A), (MOVE, 2)]
    nodes = (Model(1, 1), Model(2, 1))
    for cmd in [(SPAWN, 1), (SPAWN, 2), (SPAWN, 1), (SPAWN, 2), *start]:
        apply(nodes, cmd)
    seen = set()
    work = deque([(nodes, 0, False, False, (), start)])
    graph = Graph(0, 0, 0, 0, [])
    histories = set()
    while work:
        nodes, sent, local, duplicate, history, prefix = work.popleft()
        key = (*map(state, nodes), sent, local, duplicate, history)
        if key in seen:
            continue
        seen.add(key)
        left, right = nodes
        if len(history) == 4:
            if (sorted(history) != [1, 2, 3, 4] or left.out or right.mail[B] or
                    right.watches or left.observers or A in left.mail):
                raise RuntimeError(f"incomplete drain {prefix}")
            histories.add(history)
            graph.terminals += 1
            continue
        choices = [(MOVE, 1), (STEP, 2)]
        if B not in right.waits:
            choices.append((ARM, 2, B, 0, MAX))
        if not duplicate:
            choices.append((MOVE, 1, 5))
        if sent != 2:
            choices.append((SEND, 1, A, B, 10, sent + 1))
        elif A in left.mail:
            choices.append((EXIT, 1, A))
        if not local:
            choices.append((SEND, 2, Y, B, 10, 3))

        successors = 0
        for cmd in choices:
            script = prefix + [cmd]
            graph.scripts.append(script)
            new = deepcopy(nodes)
            row = apply(new, cmd)
            if row[0] in (BUSY, IDLE):
                if tuple(map(state, nodes)) != tuple(map(state, new)):
                    raise RuntimeError(f"blocked action mutated state {script}")
                graph.disabled += 1
                continue
            if row[0] not in (OK, STALE):
                raise RuntimeError(f"invalid transition {script}")
            trace = history
            if cmd[0] == STEP:
                if row[1] == DOWN:
                    if row[5:7] != (NORMAL, 1):
                        raise RuntimeError(f"incorrect DOWN {script}")
                    event = 4
                else:
                    event = row[5]
                trace += (event,)
                ordered = tuple(x for x in trace if x != 3)
                if ordered != (1, 2, 4)[:len(ordered)] or trace.count(3) > 1:
                    raise RuntimeError(f"duplicate or reordered signal {script}")
            successors += 1
            graph.edges += 1
            # Each productive action consumes a finite send, transfer, exit,
            # arm or receive. There are exactly 15 such actions per full path.
            if len(script) > len(start) + 15:
                raise RuntimeError(f"progress bound violated {script}")
            work.append((new, sent + int(cmd[:2] == (SEND, 1)),
                         local or cmd[:2] == (SEND, 2), duplicate or row[0] == STALE,
                         trace, script))
        if not successors:
            raise RuntimeError(f"actor deadlock {prefix}")
    graph.states = len(seen)
    # The independent local sender can appear at any of four positions.
    if histories != {(3, 1, 2, 4), (1, 3, 2, 4), (1, 2, 3, 4), (1, 2, 4, 3)}:
        raise RuntimeError(f"missing or invalid terminal outcome {histories}")
    return graph
