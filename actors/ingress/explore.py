"""Independent finite scheduler and FIFO specification. No host time or RNG."""
from collections import deque
from graphlib import TopologicalSorter
from typing import NamedTuple

POSTED, FULL, SEALED, VACANT, NOTIFY, PARKED = range(1, 7)
CLOSE, WAIT, POLL, SIGNAL, RECEIVE, SLEEP = range(5, 11)


class State(NamedTuple):
    # Writers A and B have two calls each. C and D each close once.
    pc: tuple = (0, 0, 0, 0)
    accepted: tuple = ()
    read: int = 0
    phase: str = "active"
    registered: bool = False
    due: int = -1
    token: bool = False

    @property
    def shut(self):
        return any(self.pc[2:])

    @property
    def fifo(self):
        return self.accepted[self.read:]


def edges(s, cap, fault):
    for actor, limit in enumerate((2, 2, 1, 1)):
        if s.pc[actor] == limit or actor == s.due:
            continue
        pc = list(s.pc)
        pc[actor] += 1
        t = s._replace(pc=tuple(pc))
        op = 2 * actor + pc[actor] if actor < 2 else CLOSE
        if s.shut:
            yield op, SEALED, t
        elif op != CLOSE and len(s.fifo) == cap:
            yield op, FULL, t
        else:
            if op != CLOSE:
                t = t._replace(accepted=s.accepted + (op,))
            elif fault == "discard":
                t = t._replace(read=len(s.accepted))
            if s.registered:
                t = t._replace(registered=False, due=actor)
                yield op, NOTIFY, t
            else:
                yield op, POSTED, t
    if s.due >= 0:
        deliver = fault != "lost" and (fault != "pulse" or s.phase == "asleep")
        yield SIGNAL, POSTED, s._replace(due=-1, token=deliver)
    if s.phase in ("armed", "asleep"):
        if s.token:
            yield RECEIVE, 1, s._replace(phase="recheck", token=False)
        elif s.phase == "armed":
            yield SLEEP, 0, s._replace(phase="asleep")
    elif s.phase != "done":
        # A vacant poll is an observation. Replay it, quotient the self loop.
        for op in ((WAIT, POLL) if s.phase == "active" else (POLL,)):
            if s.fifo:
                yield op, 8 + s.fifo[0], s._replace(read=s.read + 1, phase="active")
            elif s.shut:
                yield op, SEALED, s._replace(phase="done")
            elif op == WAIT:
                yield op, PARKED, s._replace(phase="armed", registered=True)
            else:
                yield op, VACANT, s


def invariant(s, cap):
    attempted = {2 * w + j + 1 for w in (0, 1) for j in range(s.pc[w])}
    waiting = s.phase in ("armed", "asleep")
    cause = bool(s.fifo) or s.shut
    return (len(s.fifo) <= cap and 0 <= s.read <= len(s.accepted)
            and set(s.accepted) <= attempted and len(set(s.accepted)) == len(s.accepted)
            and sum((s.registered, s.due >= 0, s.token)) == int(waiting)
            and (not waiting or s.registered != cause)
            and (s.phase != "recheck" or cause)
            and (s.phase != "done" or (s.shut and not s.fifo)))


def explore(cap, fault=None):
    initial = State()
    todo = deque([(initial, b"", b"")])
    graph = TopologicalSorter()
    seen = {initial}
    counts = set()
    cases = {}
    total = terminals = 0
    while todo:
        s, path, results = todo.popleft()
        outgoing = list(edges(s, cap, fault))
        if not outgoing:
            if s.pc != (2, 2, 1, 1) or s.phase != "done" or s.fifo:
                raise AssertionError(("stuck", cap, list(path), s))
            terminals += 1
        for op, status, t in outgoing:
            total += 1
            tape = path + bytes([op])
            output = results + bytes([status])
            counts.add((op, status))
            if not invariant(t, cap) or t.read - s.read != int(status > 8):
                raise AssertionError(("invalid transition", cap, list(tape), t))
            if len(tape) > 31:
                raise AssertionError("trace overflow")
            # Collapse only identical native traces (e.g. exchange of closers).
            close = SEALED if t.shut else NOTIFY if t.registered else POSTED
            suffix = bytes([close, *(8 + x for x in t.fifo), SEALED])
            expected = output.ljust(31, b"\0") + suffix.ljust(6, b"\0")
            if cases.setdefault(tape, expected) != expected:
                raise AssertionError(("ambiguous native projection", list(tape)))
            if t != s:
                graph.add(t, s)
            if t not in seen:
                seen.add(t)
                todo.append((t, tape, output))
    if len(list(graph.static_order())) != len(seen):
        raise AssertionError("incomplete graph")
    required = {(WAIT, PARKED), (POLL, VACANT), (CLOSE, NOTIFY), (CLOSE, SEALED),
                (SIGNAL, POSTED), (RECEIVE, 1), (SLEEP, 0), (POLL, SEALED)}
    if cap < 4:
        required.add((4, FULL))
    if not required <= counts:
        raise AssertionError(required - counts)
    return (len(seen), total, terminals, len(cases)), cases


EXPECTED = {1: (2714, 7488, 25, 4693), 2: (2920, 8034, 21, 5039),
            3: (3006, 8168, 19, 5103), 4: (3048, 8204, 19, 5115)}


def compare(binary):
    import subprocess
    for defect in ("lost", "pulse", "discard"):
        try:
            explore(1, defect)
        except AssertionError as err:
            if err.args[0][0] != "invalid transition":
                raise
        else:
            raise RuntimeError(f"missed model defect {defect}")
    for cap, target in EXPECTED.items():
        stats, cases = explore(cap)
        if stats != target:
            raise RuntimeError(f"coverage changed for {cap}: {stats}")
        data = b"".join(bytes([cap]) + t.ljust(31, b"\0") for t in cases)
        output = subprocess.check_output([binary], input=data, timeout=60)
        if len(output) != 37 * len(cases):
            raise RuntimeError(f"short or extra replay output, capacity {cap}: {len(output)}")
        for i, (tape, expected) in enumerate(cases.items()):
            actual = output[i * 37:(i + 1) * 37]
            if actual != expected:
                raise RuntimeError(f"capacity {cap}, replay {list(tape)}: {list(actual)} != {list(expected)}")
        print(f"Ingress capacity {cap}: {stats[0]} states, {stats[1]} edges, "
              f"{stats[2]} drained terminals, {stats[3]} distinct native replays")
