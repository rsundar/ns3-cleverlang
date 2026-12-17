"""Independent one-worker model. Every duration and timestamp is integer ns.

Each input is applied before a single arbitration. The model predicts what
should happen. Only the input tape (never a decision or expected head) goes
to the native process.
"""

from collections import deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
from itertools import product

EMPTY = (1 << 64) - 1
MAX_TICK = (1 << 63) - 1
MAX_STEPS = 4096
DEFAULT, REALTIME, HARD = range(3)
POLL, PAUSE, RESUME, CLOSE, FAIL_BIND = range(5)
SKIP, ACCEPT, FULL, REJECT = range(4)
CLOSED, TAKE, DISPATCH, PARK, TIMED, MISSED, EXHAUSTED = range(7)
TERMINAL = {CLOSED: 0, MISSED: 1, EXHAUSTED: 2}
FIELDS = ("wall publication choice now registered processed admitted head uid "
          "delivered accepted releases mailbox").split()


@dataclass(frozen=True)
class Input:
    at: int
    control: int = POLL
    delay: int = EMPTY
    child: int = EMPTY

    def encode(self):
        return f"{self.at} {self.control} {self.delay} {self.child}\n"


@dataclass(frozen=True)
class Script:
    name: str
    mode: int
    commands: tuple
    limit: int = 0
    drain: bool = False

    def encode(self):
        return f"{self.mode} {self.limit}\n" + "".join(c.encode() for c in self.commands)


@dataclass
class Worker:
    mode: int
    limit: int
    wall: int = 0
    now: int = 0
    paused: bool = False
    accepted: int = 0
    registered: int = 0
    processed: int = 0
    mailbox: tuple = ()
    local: deque = field(default_factory=deque)
    pending: list = field(default_factory=list)
    previous: int = PARK
    admitted: bool = False
    external_taken: bool = False

    def publish(self, c, label):
        if c.delay == EMPTY:
            return SKIP
        if c.control == CLOSE:
            return REJECT
        if self.mailbox:
            return FULL
        base = self.now if self.mode == DEFAULT else self.wall
        if base + c.delay > MAX_TICK:
            return REJECT
        # Default publications have a relative delay until owner admission.
        when = c.delay if self.mode == DEFAULT else base + c.delay
        self.mailbox = (when, label, c.child)
        self.accepted += 1
        return ACCEPT

    def choose(self, control):
        if control == CLOSE:
            return CLOSED
        if self.paused:
            return PARK
        if self.local:
            return TAKE
        if not self.pending:
            return TAKE if self.mailbox else PARK
        tick = self.pending[0][0]
        if self.mode != DEFAULT and tick > self.wall:
            return TAKE if self.mailbox else TIMED
        if self.mailbox:
            if not self.external_taken or (self.mode != DEFAULT and self.mailbox[0] < tick):
                return TAKE
        if self.mode == HARD and self.wall - tick > self.limit:
            return MISSED
        return DISPATCH

    def take(self, control):
        self.external_taken = not bool(self.local)
        if self.local:
            tick, label, child = self.local.popleft()
        else:
            # The fault targets the very first table allocation only.
            if control == FAIL_BIND:
                if self.registered:
                    raise ValueError("binding failure requires a fresh worker")
                return EXHAUSTED
            tick, label, child = self.mailbox
            self.mailbox = ()
            if self.mode == DEFAULT:
                tick += self.now
        if tick > MAX_TICK:
            return EXHAUSTED
        heappush(self.pending, (tick, 4 + self.registered, label, child))
        self.registered += 1
        self.admitted = True
        return TAKE

    def step(self, c, label):
        if self.previous in TERMINAL or not self.wall <= c.at <= MAX_TICK:
            raise ValueError("terminated worker or invalid virtual tick")
        self.wall = c.at
        if c.control in (PAUSE, RESUME):
            self.paused = c.control == PAUSE
        pub = self.publish(c, label)
        delivered = 0
        choice = self.choose(c.control)
        if choice == TAKE:
            choice = self.take(c.control)
        elif choice == DISPATCH:
            self.now, _, delivered, child = heappop(self.pending)
            self.admitted = self.external_taken = False
            self.processed += 1
            if self.now + child <= MAX_TICK:
                self.local.append((self.now + child, MAX_STEPS + delivered, EMPTY))
                self.accepted += 1
        self.previous = choice
        tick, uid = self.pending[0][:2] if self.pending else (EMPTY, 0)
        # Every invocation has a release hook. Residual bindings release on free.
        return (self.wall, pub, choice, self.now, self.registered, self.processed,
                int(self.admitted), tick, uid, delivered, self.accepted,
                self.processed, int(bool(self.mailbox)))


def expected(case):
    if not 0 < len(case.commands) <= MAX_STEPS:
        raise ValueError("invalid poll count")
    worker = Worker(case.mode, case.limit)
    for i, cmd in enumerate(case.commands, 1):
        yield worker.step(cmd, i)
    if worker.previous not in TERMINAL:
        raise ValueError(f"unterminated script {case.name}")
    if case.drain and (worker.processed != worker.accepted or worker.pending
                       or worker.mailbox or worker.local):
        raise RuntimeError(f"{case.name}: failed to drain outstanding work")
    yield ("end", TERMINAL[worker.previous], worker.accepted)


def scenarios():
    # With the second publication waiting at dispatch, its default target
    # must use the new model tick. A nested child also competes with it.
    yield Script("admission", DEFAULT, (
        Input(0), Input(0, delay=20, child=0), Input(1, delay=3),
        Input(2, delay=9), Input(2), Input(3), Input(4), Input(4, CLOSE)))
    yield Script("earlier", REALTIME, (
        Input(0, delay=100), Input(1), Input(2, delay=8, child=0),
        Input(9), Input(10), Input(10), Input(10), Input(10),
        Input(100), Input(100, CLOSE)))
    yield Script("paused", REALTIME, (
        Input(1, PAUSE, 5), Input(12, PAUSE, 3), Input(12, RESUME),
        Input(12), Input(13, CLOSE, 0)))
    yield Script("boundary", HARD, (
        Input(0, delay=10), Input(12), Input(13, CLOSE)), 2)
    yield Script("miss", HARD, (Input(0, delay=10), Input(1, PAUSE), Input(13, RESUME)), 2)
    yield Script("cleanup", DEFAULT, (
        Input(0, delay=4, child=8), Input(0, delay=9), Input(1, CLOSE)))
    yield Script("bind", DEFAULT, (Input(0, FAIL_BIND, 5),))
    yield Script("overflow", REALTIME, (
        Input(5, delay=MAX_TICK), Input(6, delay=MAX_TICK - 6, child=1),
        Input(7), Input(MAX_TICK), Input(MAX_TICK, CLOSE)))
    yield Script("late-overflow", DEFAULT, (
        Input(0, delay=MAX_TICK), Input(1, delay=1), Input(1)))
    # All length-four prefixes in a finite alphabet, including repeated
    # controls, equal ticks, backpressure and submission during a pause.
    alphabet = ((POLL, EMPTY), (POLL, 0), (POLL, 5), (PAUSE, 2), (RESUME, EMPTY))
    for mode in (DEFAULT, REALTIME):
        for index, actions in enumerate(product(alphabet, repeat=4)):
            commands = tuple(Input(t, *a) for t, a in zip((0, 0, 1, 8), actions))
            yield Script(f"prefix-{mode}-{index}", mode, commands + (Input(8, CLOSE),))


    for seed in range(128):
        yield campaign(seed)


def campaign(seed):
    # Independent of the packet generator. No consumption of interpreter
    # randomness, no observation of the worker to decide future inputs.
    state = seed
    tick = 0
    commands = []
    for _ in range(96):
        state = (1664525 * state + 1013904223) & 0xffffffff
        tick += (state >> 24) % 5
        control = (PAUSE, RESUME, RESUME)[state % 3] if state & 8 else POLL
        delay = (state >> 10) % 32 if state & 16 else EMPTY
        child = (state >> 16) % 8 if delay != EMPTY and state & 32 else EMPTY
        commands.append(Input(tick, control, delay, child))
    # Bounded recovery phase. At most 96 roots plus one child each.
    # Each outstanding item needs at most one TAKE and one DISPATCH.
    # A 32 ns increment makes every previously submitted timer due.
    for i in range(2 * 2 * 96):
        tick += 32
        commands.append(Input(tick, RESUME if i == 0 else POLL))
    commands.append(Input(tick, CLOSE))
    return Script(f"seed-{seed}", seed % 2, tuple(commands), drain=True)
