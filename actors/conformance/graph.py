"""Finite actor interleavings. Replay every edge from a shortest prefix."""
from collections import deque
from copy import deepcopy
from dataclasses import dataclass

from .oracle import (A, B, X, Y, MAX, Model, state, SPAWN, SEND, MOVE, MONITOR,
                     ARM, EXIT, STEP, OK, STALE, BUSY, IDLE, DOWN, NORMAL, CUT, OFF, WATCH, CANCEL, TIMEOUT,
                     DEMONITOR, ARM_DOWN, CLOCK, BAD)
from .refinement import transition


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
        transition(nodes, cmd)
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
            row = transition(new, cmd)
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


def control_graph(plans, capacity, limit=10000):
    """Enumerate all shuffles of two client programs and transport moves.
    A client may observe a refused watch. Neither transport may require
    another client's action to settle a terminal reply after both exit.
    """
    nodes = (Model(1, capacity), Model(2, capacity))
    for side in (1, 2, 1, 2):
        transition(nodes, (SPAWN, side))
    g = Graph(0, 0, 0, 0, [])
    work = deque([(nodes, (0, 0), [])])
    seen = set()
    while work:
        ns, pcs, path = work.popleft()
        key = (pcs, *map(state, ns))
        if key in seen:
            continue
        if len(seen) == limit:
            raise RuntimeError(f"control graph cutoff at {path}")
        seen.add(key)
        choices = [(i, plans[i][pcs[i]]) for i in (0, 1) if pcs[i] < len(plans[i])]
        choices.extend((None, (MOVE, n.side)) for n in ns if n.out)
        if not choices:
            for n in ns:
                if (n.retiring or n.watches or n.observers or n.waits or
                        any(n.mail.values()) or n.requests() or n.replies()):
                    raise RuntimeError(f"undrained control state {path}")
            g.terminals += 1
            continue
        enabled = False
        for index, cmd in choices:
            script = path + [cmd]
            g.scripts.append(script)
            new = deepcopy(ns)
            result = transition(new, cmd)[0]
            next_pcs = list(pcs)
            if index is None:
                if result in (BUSY, OFF):
                    g.disabled += 1
                    continue
                # With client PCs fixed, moves decrease a second rank.
                # A request can make at most one reply. A reply makes none.
                if result != OK or wire_rank(new) >= wire_rank(ns):
                    raise RuntimeError(f"invalid control progress {script}")
            else:
                if cmd[0] == MONITOR and not result and new[index].online:
                    if len(new[index].retiring) + len(new[index].watches) < capacity:
                        raise RuntimeError(f"spurious watch refusal {script}")
                elif cmd[0] != MONITOR and result != OK:
                    raise RuntimeError(f"refused client command {script}")
                next_pcs[index] += 1
            g.edges += 1
            enabled = True
            work.append((new, tuple(next_pcs), script))
        if not enabled:
            raise RuntimeError(f"control deadlock {path}")
    g.states = len(seen)
    if not g.terminals:
        raise RuntimeError("control graph has no terminal")
    return g


def wire_rank(nodes):
    return sum(2 if m[0] in (WATCH, CANCEL) else 1 for n in nodes for m in n.out)


def scheduler_graph():
    """Three armed local actors. After each successful turn the served
    actor gets a new ready timeout or one new message. Each edge is a full
    turn. Detect cycles avoiding service to any continuously ready PID.
    """
    nodes = (Model(1, 1), Model(2, 1))
    prefix = [(SPAWN, 1)] + [(ARM, 1, pid, 0, 0) for pid in (A, X, X + 1)]
    for cmd in [(SPAWN, side) for side in (1, 2, 1, 2)] + prefix:
        transition(nodes, cmd)
    g = Graph(0, 0, 0, 0, [])
    work = deque([(nodes, prefix)])
    edges = {}
    while work:
        ns, path = work.popleft()
        key = state(ns[0])
        if key in edges:
            continue
        if len(edges) >= 32:
            raise RuntimeError(f"scheduler cutoff {path}")
        edges[key] = []
        for message in (False, True):
            new = deepcopy(ns)
            row = transition(new, (STEP, 1))
            pid = row[3]
            if row[0] not in (OK, TIMEOUT) or pid not in ns[0].waits:
                raise RuntimeError(f"no ready actor scheduled {path}")
            actions = [(ARM, 1, pid, 0, 0)]
            if message:
                actions.append((SEND, 1, pid, pid, 1, 1))
            for cmd in actions:
                if transition(new, cmd)[0] != OK:
                    raise RuntimeError(f"failed scheduler setup {path}")
            script = path + [(STEP, 1)] + actions
            g.scripts.append(script)
            g.edges += 1
            edges[key].append((state(new[0]), pid))
            work.append((new, script))
    g.states = len(edges)
    for target in (A, X, X + 1):
        # Remove turns serving target. The remaining graph must be acyclic,
        # with no path of three successive turns omitting target.
        pending = set(edges)
        for _ in range(3):
            pending = {v for u in pending for v, pid in edges[u] if pid != target}
        if pending:
            raise RuntimeError(f"starvation or bound violation for {target}")
    return g


def receive_graph():
    """Close a cyclic one-receiver automaton under all actions, including
    failed retries. A host can always choose to stop or advance its clock.
    """
    nodes = (Model(1, 1), Model(2, 1))
    for side in (1, 2, 1, 2):
        transition(nodes, (SPAWN, side))
    g = Graph(0, 0, 0, 0, [])
    work, seen = deque([(nodes, [])]), set()
    choices = ([(ARM, 1, A, tag, deadline) for tag in (0, 1, 2) for deadline in (0, 1, MAX)]
               + [(SEND, 1, X, A, tag, tag) for tag in (1, 2)]
               + [(STEP, 1), (CLOCK, 1, 1), (EXIT, 1, A)])
    while work:
        ns, path = work.popleft()
        key = state(ns[0])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 128:
            raise RuntimeError(f"receive cutoff {path}")
        changed = False
        for cmd in choices:
            script = path + [cmd]
            g.scripts.append(script)
            new = deepcopy(ns)
            status = transition(new, cmd)[0]
            if status not in (OK, IDLE, TIMEOUT, BUSY, BAD):
                raise RuntimeError(f"bad receive transition {script}")
            if state(new[0]) == key:
                g.disabled += 1
                continue
            changed = True
            g.edges += 1
            work.append((new, script))
        if not changed:
            if A in ns[0].mail or ns[0].now != 1:
                raise RuntimeError(f"receive dead end {path}")
            g.terminals += 1
    g.states = len(seen)
    return g


def withdrawal_graph():
    """One live watcher, one target. Interleave normal exit and every
    available transfer with withdrawal, optional flush and a due receive.
    A final flush makes every terminal a drain assertion.
    """
    nodes = (Model(1, 1), Model(2, 1))
    start = [(MONITOR, 1, A, B)]
    for cmd in [(SPAWN, s) for s in (1, 2, 1, 2)] + start:
        transition(nodes, cmd)
    g = Graph(0, 0, 0, 0, [])
    work, seen = deque([(nodes, 0, start)]), set()
    while work:
        ns, pc, path = work.popleft()
        key = (pc, *map(state, ns))
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 1000:
            raise RuntimeError(f"withdrawal cutoff {path}")
        choices = [[(DEMONITOR, 1, A, 1, flush) for flush in (0, 1)],
                   [(ARM_DOWN, 1, A, 1, 0)], [(STEP, 1)], [(DEMONITOR, 1, A, 1, 1)], []][pc]
        choices.extend((MOVE, n.side) for n in ns if n.out)
        if B in ns[1].mail:
            choices.append((EXIT, 2, B))
        if not choices:
            if any(n.watches or n.retiring or n.observers or n.waits or any(n.mail.values()) for n in ns):
                raise RuntimeError(f"withdrawal leak {path}")
            g.terminals += 1
        for cmd in choices:
            script = path + [cmd]
            new = deepcopy(ns)
            row = transition(new, cmd)
            if cmd[0] == DEMONITOR:
                if row[0] != int(1 in ns[0].watches):
                    raise RuntimeError(f"withdrawal info {script}")
            elif cmd[0] == STEP:
                want = OK if ns[0].mail[A] else TIMEOUT
                if row[0] != want or (want == OK and row[6] != 1):
                    raise RuntimeError(f"withdrawal delivery {script}")
            elif row[0] != OK or (cmd[0] == MOVE and wire_rank(new) >= wire_rank(ns)):
                raise RuntimeError(f"withdrawal progress {script}")
            g.edges += 1
            g.scripts.append(script)
            work.append((new, pc + (cmd[0] not in (EXIT, MOVE)), script))
    g.states = len(seen)
    return g


def extra_graphs():
    cross = ([(MONITOR, 1, A, B), (EXIT, 1, A), (MONITOR, 1, X, Y), (EXIT, 1, X)],
             [(MONITOR, 2, B, A), (EXIT, 2, B), (MONITOR, 2, Y, X), (EXIT, 2, Y)])
    cut = ([(MONITOR, 1, A, B), (EXIT, 1, A), (CUT, 1)],
           [(MONITOR, 2, B, A), (EXIT, 2, B), (CUT, 2)])
    return [("churn", 1, control_graph(cross, 1)), ("dual", 2, control_graph(cross, 2)),
            ("loss", 1, control_graph(cut, 1)), ("turn", 1, scheduler_graph()),
            ("receive", 1, receive_graph()), ("withdrawal", 1, withdrawal_graph())]
