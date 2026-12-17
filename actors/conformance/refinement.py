"""Exact native-state projection and inductive checks on the two-node model."""
from collections import Counter
from struct import pack

from .oracle import (BASE, MAX, DATA, WATCH, DOWN, CANCEL, CANCELLED,
                     state, apply, BAD, BUSY, IDLE, OFF, GAP,
                     SPAWN, MONITOR, STEP, EXIT, MOVE, CUT, DEMONITOR)


def snapshot(n):
    words = [n.side, 7, n.capacity, n.cursor, n.serial, n.total, n.wake()]
    for i in range(1, n.total + 1):
        pid = BASE * n.side + i
        words.extend((pid in n.mail, pid in n.waits, *n.waits.get(pid, (0, MAX, 0))))
        for msg in n.mail.get(pid, []):
            words.extend(msg)
        words.append(0)
    for group in ([(*pair, ref) for ref, pair in n.watches.items()], n.observers,
                  [(*pair, ref) for ref, pair in n.retiring.items()]):
        words.append(len(group))
        for watcher, target, ref in group:
            words.extend((WATCH, watcher, target, 0, 0, ref))
    words.append(2)
    for side in (1, 2):
        words.extend((1, 0, 0) if n.side == side else (n.online, n.issued, n.received))
    for seq, msg in enumerate(n.out, n.issued - len(n.out) + 1):
        words.extend((2, 7, seq, *msg))
    return pack(f"<{len(words)}Q", *words)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def invariant(nodes):
    for n, other in (nodes, nodes[::-1]):
        cap = n.capacity
        require(0 <= n.cursor <= n.total <= 4096 and n.now < MAX, "cursor or clock")
        require(n.waits.keys() <= n.mail.keys(), "dead receiver armed")
        require(all(n.local(p) and 1 <= p % BASE <= n.total for p in n.mail), "pid ownership")
        require(len(set(n.observers)) == len(n.observers), "duplicate observer")
        notices = []
        for pid, box in n.mail.items():
            require(sum(m[0] == DATA for m in box) <= cap, "mailbox overflow")
            for kind, src, dest, tag, value, ref in box:
                require(pid == dest, "cross-mailbox delivery")
                if kind == DOWN:
                    require(tag == MAX and 1 <= value <= 3, "invalid notice")
                    notices.append(ref)
                else:
                    require(kind == DATA and 0 < tag < MAX and not ref, "invalid user mail")
        credits = [*n.watches, *n.retiring, *notices]
        require(len(credits) == len(set(credits)) <= cap, "double-spent watch credit")
        require(all(0 < ref <= n.serial for ref in credits), "unissued reference")
        require(all(w in n.mail for w, _ in n.watches.values()), "dead watcher")
        require(all(n.local(w) and not n.local(t) for w, t in n.retiring.values()),
                "invalid pending cancellation")
        require(all(t in n.mail for w, t, ref in n.observers), "dead target")
        require(n.requests() <= 3 * cap and n.replies() <= cap, "control overflow")
        require(sum(m[0] == DATA for m in n.out) <= cap, "wire overflow")
        require(all(n.local(m[1]) and other.local(m[2]) for m in n.out), "wire routing")
        require(n.received <= other.issued, "phantom acceptance")
        if not n.online:
            require(not n.out and not n.retiring and not n.requests() and not n.replies(),
                    "residual state after disconnect")
        local = {(w, t, r) for r, (w, t) in n.watches.items() if n.local(t)}
        require(local == {o for o in n.observers if n.local(o[0])}, "unpaired local monitor")
        if n.online and other.online:
            require(n.issued == len(n.out) + other.received, "wire sequence conservation")
            # Each outstanding reference has exactly one obligation: an unsent
            # watch, an installed observer or a terminal response in transit.
            held = Counter((w, t, r) for group in (n.watches, n.retiring)
                           for r, (w, t) in group.items() if not n.local(t))
            due = Counter((m[1], m[2], m[5]) for m in n.out if m[0] == WATCH)
            due.update(o for o in other.observers if n.local(o[0]))
            due.update((m[2], m[1], m[5]) for m in other.out if m[0] in (DOWN, CANCELLED))
            require(held == due, "missing or duplicate terminal obligation")


def transition(nodes, cmd):
    before = tuple(map(state, nodes))
    ready = nodes[cmd[1] - 1].wake() == nodes[cmd[1] - 1].now if cmd[0] == STEP else None
    row = apply(nodes, cmd)
    if cmd[0] == STEP:
        require((row[0] != IDLE) == ready, "wake disagrees with step")
    if cmd[0] == DEMONITOR:
        _, side, pid, ref, flush = cmd
        n = nodes[side - 1]
        require(n.watches.get(ref, (None,))[0] != pid, "withdrawal left active watch")
        if flush or row[0]:
            require(all(m[0] != DOWN or m[5] != ref for m in n.mail.get(pid, [])),
                    "notice after withdrawal or flush")
    # MOVE with a duplicate fault returns STALE after accepting the original.
    # Only spawn and monitor use zero for refusal. STEP may time out and disarm.
    refused = (row[0] == 0 if cmd[0] in (SPAWN, MONITOR)
               else row[0] in (BAD, BUSY, IDLE, OFF, GAP))
    if refused:
        require(before == tuple(map(state, nodes)), "refused action mutated state")
    for old, n in zip(before, nodes):
        require(old.now <= n.now and old.total <= n.total and old.serial <= n.serial,
                "clock, PID or reference regression")
        require(old.online or not n.online, "resurrected session")
        previous = dict(old.mail)
        require(all(p in previous or p % BASE > old.total for p in n.mail), "PID reuse")
        require(old.issued <= n.issued and old.received <= n.received <= old.received + 1,
                "sequence regression or skip")
    invariant(nodes)
    return row


def project(nodes):
    """One abstract state byte per remote reference, while the link is intact."""
    bits = {}
    for n, peer in (nodes, nodes[::-1]):
        def mark(ref, mask):
            key = n.side, ref
            bits[key] = bits.get(key, 0) | mask
        for ref, (_, t) in n.watches.items():
            if not n.local(t):
                mark(ref, 1)
        for ref in n.retiring:
            mark(ref, 2)
        for m in n.out:
            if m[0] == WATCH:
                mark(m[5], 4)
        for w, t, ref in peer.observers:
            if n.local(w):
                mark(ref, 8)
        for m in peer.out:
            if m[0] in (DOWN, CANCELLED):
                mark(m[5], 16 if m[0] == DOWN else 32)
        for box in n.mail.values():
            for m in box:
                if m[0] == DOWN and not n.local(m[1]):
                    mark(m[5], 64)
    return bits


def check_projection(table, old, nodes, cmd, row, coverage):
    op, side = cmd[:2]
    new = project(nodes)
    if op == CUT:
        # Only the cutting owner's references are settled locally. Discard
        # remote duties for this direction, including any buffered reply.
        old = {key: s for key, s in old.items() if key[0] == side}
        new = {key: s & 67 for key, s in new.items() if key[0] == side and s & 67}
    for key in old.keys() | new.keys():
        actor, ref = key
        if key not in old:
            require(op == MONITOR and row[0] == ref and side == actor and new[key] == 5,
                    "reference appeared without a watch")
            continue
        src, dst = old[key], new.get(key, 0)
        action = 0
        if src != dst:
            if op == CUT:
                action = 6
            elif op == STEP:
                require(src == 64 and row[6] == ref and side == actor, "wrong notice consumed")
                dst, action = 128, 7
            elif op == DEMONITOR:
                require(actor == side and ref == cmd[3], "withdrawal changed unrelated reference")
                action = 9 if cmd[4] else 8
            elif op == EXIT:
                action = 3 if actor == side else 2
            elif op == MOVE:
                if src & 4:
                    action = 1 if dst & 8 else 2
                elif src & 8:
                    action = 4
                else:
                    action = 5
            else:
                raise RuntimeError("monitor changed on unrelated operation")
        require(table[src, action] == dst, f"credit {key}: {src} via {action} to {dst}")
        if src != dst and coverage is not None:
            coverage.add((src, action, dst))


def check_credit_coverage(table, observed):
    """Derive every reachable non-stuttering edge from the compiled model."""
    todo, states, expected = [5], {5}, set()
    while todo:
        src = todo.pop()
        for op in range(1, 10):
            dst = table[src, op]
            if dst != src:
                expected.add((src, op, dst))
            if dst not in states:
                states.add(dst)
                todo.append(dst)
    if len(states) != 10 or len(expected) != 29 or expected != observed:
        raise RuntimeError(f"credit graph {states}, missing {expected - observed}, "
                           f"unexpected {observed - expected}")
    print(f"Actors: covered {len(states)} credit states and {len(expected)} state-changing edges")
