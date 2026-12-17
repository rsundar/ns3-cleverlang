"""Independent two-node reference. Per-process lists, one FIFO per direction.
Time is an input word. No calls into the runtime, sleeps or host clock reads.
"""
from collections import deque, namedtuple
from dataclasses import dataclass, field

BASE = 1 << 32
MAX = (1 << 64) - 1
EMPTY = (0,) * 6
SPAWN, SEND, MOVE, ARM, STEP, CLOCK, MONITOR, EXIT, CUT = range(1, 10)
DEMONITOR, ARM_DOWN = 11, 12
OK, BUSY, BAD, OFF, STALE, GAP, IDLE, TIMEOUT = range(1, 9)
DATA, WATCH, DOWN, CANCEL, CANCELLED = range(1, 6)
NORMAL, NOPROC, LOST = range(1, 4)
A, B = BASE + 1, 2 * BASE + 1
X, Y = A + 1, B + 1


@dataclass
class Model:
    side: int
    capacity: int
    now: int = 0
    cursor: int = 0
    total: int = 0
    serial: int = 0
    issued: int = 0
    received: int = 0
    online: bool = True
    mail: dict = field(default_factory=dict)
    waits: dict = field(default_factory=dict)
    watches: dict = field(default_factory=dict)
    retiring: dict = field(default_factory=dict)
    observers: list = field(default_factory=list)
    out: deque = field(default_factory=deque)

    def state(self):
        return (self.now, sum(map(len, self.mail.values())), len(self.out),
                len(self.watches), len(self.observers), self.issued,
                self.received, int(self.online))

    def local(self, pid):
        return pid // BASE == self.side

    def requests(self):
        return (sum(m[0] in (WATCH, CANCEL) for m in self.out)
                + sum(not self.local(t) for _, t in self.watches.values()))

    def replies(self):
        return (sum(m[0] in (DOWN, CANCELLED) for m in self.out)
                + sum(not self.local(w) for w, _, _ in self.observers))

    def emit(self, msg):
        self.issued += 1
        self.out.append(msg)

    def down(self, watcher, target, ref, reason):
        notice = (DOWN, target, watcher, MAX, reason, ref)
        if not self.local(watcher):
            self.emit(notice)
        elif self.watches.pop(ref, None) is not None and watcher in self.mail:
            self.mail[watcher].append(notice)

    def route(self, msg):
        kind, p, q, tag, value, ref = msg
        if kind == DATA:
            if q in self.mail:
                if sum(m[0] == DATA for m in self.mail[q]) >= self.capacity:
                    return BUSY
                self.mail[q].append(msg)
        elif kind == WATCH:
            if not self.local(p) and self.replies() >= self.capacity:
                return BAD
            if q in self.mail:
                self.observers.append((p, q, ref))
            else:
                self.down(p, q, ref, NOPROC)
        elif kind == CANCEL:
            if (p, q, ref) in self.observers:
                self.observers.remove((p, q, ref))
                self.emit((CANCELLED, q, p, 0, 0, ref))
        else:
            if kind == DOWN and self.watches.get(ref) == (q, p):
                self.down(q, p, ref, value)
            elif self.retiring.get(ref) == (q, p):
                del self.retiring[ref]
            else:
                return BAD
        return OK

    def wake(self):
        earliest = MAX
        for pid, (tag, deadline, ref) in self.waits.items():
            if any((not tag or msg[3] == tag) and (not ref or msg[5] == ref)
                   for msg in self.mail[pid]):
                return self.now
            earliest = min(earliest, deadline)
        return max(self.now, earliest)

    def turn(self):
        for offset in range(self.total):
            position = (self.cursor + offset) % self.total
            pid = self.side * BASE + position + 1
            if pid not in self.waits:
                continue
            tag, deadline, ref = self.waits[pid]
            box = self.mail[pid]
            match = next((i for i, m in enumerate(box) if (not tag or m[3] == tag)
                          and (not ref or m[5] == ref)), None)
            if match is None and deadline > self.now:
                continue
            self.cursor = position + 1
            del self.waits[pid]
            if match is None:
                return TIMEOUT, (0, 0, pid, tag, 0, 0)
            return OK, box.pop(match)
        return IDLE, EMPTY

    def action(self, peer, op, p=0, q=0, x=0, y=0):
        if op == SPAWN:
            if self.total == 4096:
                return 0
            self.total += 1
            pid = self.side * BASE + self.total
            self.mail[pid] = []
            return pid
        if op == MOVE:
            if not self.out:
                return IDLE
            if p in (1, 2, 3, 6, 7, 8):
                return BAD
            if not peer.online:
                return OFF
            if p == 4:
                return GAP
            result = peer.route(self.out[0])
            if result == OK:
                self.out.popleft()
                peer.received += 1
                if p == 5:
                    return STALE
            return result
        if op == CUT:
            if not self.online:
                return OFF
            self.online = False
            self.out.clear()
            self.retiring.clear()
            self.observers = [w for w in self.observers if self.local(w[0])]
            for ref, (watcher, target) in reversed(list(self.watches.items())):
                if not self.local(target):
                    self.down(watcher, target, ref, LOST)
            return OK
        if op == CLOCK:
            if p < self.now or p == MAX:
                return BAD
            self.now = p
            return OK
        if op == DEMONITOR:
            if p not in self.mail or not q:
                return 0
            if q in self.watches and self.watches[q][0] == p:
                w, target = self.watches.pop(q)
                if self.local(target):
                    self.observers.remove((w, target, q))
                else:
                    self.retiring[q] = (w, target)
                    self.emit((CANCEL, w, target, 0, 0, q))
                return 1
            if x:
                self.mail[p] = [m for m in self.mail[p] if m[0] != DOWN or m[5] != q]
            return 0
        if p not in self.mail or (op in (SEND, MONITOR) and
                                  (q // BASE not in (1, 2) or not 1 <= q % BASE <= 4096)):
            return 0 if op == MONITOR else BAD
        if op in (ARM, ARM_DOWN):
            if op == ARM_DOWN and not q:
                return BAD
            if p in self.waits:
                return BUSY
            self.waits[p] = (q, x, 0) if op == ARM else (MAX, x, q)
        elif op == EXIT:
            del self.mail[p]
            self.waits.pop(p, None)
            for ref, (w, target) in reversed(list(self.watches.items())):
                if w == p:
                    del self.watches[ref]
                    if not self.local(target):
                        self.retiring[ref] = (p, target)
                        self.emit((CANCEL, p, target, 0, 0, ref))
            for w, t, ref in reversed(self.observers[:]):
                if p in (w, t):
                    self.observers.remove((w, t, ref))
                    if w != p:
                        self.down(w, t, ref, NORMAL)
        elif op == SEND:
            if x in (0, MAX):
                return BAD
            msg = (DATA, p, q, x, y, 0)
            if self.local(q):
                return self.route(msg)
            if not self.online:
                return OFF
            if sum(m[0] == DATA for m in self.out) >= self.capacity:
                return BUSY
            self.emit(msg)
        elif op == MONITOR:
            used = len(self.watches) + len(self.retiring)
            used += sum(m[0] == DOWN for box in self.mail.values() for m in box)
            if used >= self.capacity or (not self.local(q) and self.online and
                                         self.requests() + 2 > 3 * self.capacity):
                return 0
            self.serial += 1
            self.watches[self.serial] = (p, q)
            msg = (WATCH, p, q, 0, 0, self.serial)
            if self.local(q):
                self.route(msg)
            elif self.online:
                self.emit(msg)
            else:
                self.down(p, q, self.serial, LOST)
            return self.serial
        else:
            raise ValueError(op)
        return OK


def apply(nodes, cmd):
    op, side, *args = cmd
    n, peer = nodes[side - 1], nodes[2 - side]
    if op == STEP:
        status, signal = n.turn()
    else:
        status, signal = n.action(peer, op, *args), EMPTY
    return (status, *signal, *nodes[0].state(), *nodes[1].state())


FrozenNode = namedtuple("FrozenNode", "side capacity now cursor total serial issued received "
                       "online mail waits watches observers retiring out")


def state(n):
    # Include ordering inside each mailbox, registration and transport state.
    return FrozenNode(n.side, n.capacity, n.now, n.cursor, n.total, n.serial, n.issued,
                      n.received, n.online, tuple((k, tuple(v)) for k, v in n.mail.items()),
                      tuple(n.waits.items()), tuple(n.watches.items()),
                      tuple(n.observers), tuple(n.retiring.items()), tuple(n.out))
