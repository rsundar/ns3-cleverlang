"""Differential testing of the production actor API under virtual deliveries."""
import itertools
from pathlib import Path
import random
import struct
import subprocess

from step.check import competing_interpreter, execute
from .live import loopback
from .mutations import check_mutations
from .graph import explore
from .oracle import (A, B, X, Y, MAX, Model, apply, SPAWN, ARM, SEND, MOVE,
                     STEP, CLOCK, EXIT, CUT, MONITOR, OK, IDLE)

COMMAND = struct.Struct("<6Q")
ROW = struct.Struct("<23Q")
START = [(SPAWN, 1), (SPAWN, 2), (SPAWN, 1), (SPAWN, 2)]


def cases(graph):
    yield "select", 2, [
        (SEND, 1, A, B, 1, 101), (SEND, 1, A, B, 2, 102),
        (MOVE, 1), (MOVE, 1), (ARM, 2, B, 2, 0), (STEP, 2),
        (ARM, 2, B, 3, 7), (CLOCK, 2, 6), (STEP, 2), (CLOCK, 2, 7),
        (STEP, 2), (ARM, 2, B, 0, 0), (STEP, 2), (CLOCK, 2, 6)]
    yield "wire", 1, [
        (SEND, 1, A, B, 3, MAX), (SEND, 1, A, B, 3, 0),
        *((MOVE, 1, fault) for fault in range(1, 6)), (ARM, 2, B, 0, MAX), (STEP, 2)]
    yield "blocked", 1, [
        (SEND, 2, Y, B, 1, 0), (SEND, 1, A, B, 1, 1), (MOVE, 1),
        (ARM, 2, B, 0, 0), (STEP, 2), (MOVE, 1), (ARM, 2, B, 0, 0), (STEP, 2)]
    yield "fair", 3, [
        (SEND, 2, B, B, 3, 42), (SEND, 2, B, B, 3, 43), (SEND, 2, B, Y, 3, 44),
        (ARM, 2, B, 0, MAX), (ARM, 2, Y, 0, MAX), (STEP, 2),
        (ARM, 2, B, 0, MAX), (STEP, 2), (STEP, 2)]
    yield "cancel", 1, [
        (MONITOR, 1, A, B), (EXIT, 1, A), (MOVE, 1), (MOVE, 1), (EXIT, 2, B),
        (MOVE, 2), (SPAWN, 1), (SEND, 1, A, B, 1, 0)]
    yield "cut", 2, [
        (MONITOR, 1, A, B), (MOVE, 1), (SEND, 2, B, A, 1, 42), (MOVE, 2),
        (EXIT, 2, B), (CUT, 1), (MOVE, 2), (CUT, 2), (CUT, 1),
        (ARM, 1, A, 0, MAX), (STEP, 1), (ARM, 1, A, 0, MAX), (STEP, 1),
        (MONITOR, 1, A, B), (ARM, 1, A, MAX, MAX), (STEP, 1)]
    yield "no-process", 1, [
        (EXIT, 2, B), (MONITOR, 1, A, B), (MOVE, 1), (MOVE, 2),
        (ARM, 1, A, MAX, MAX), (STEP, 1), (MONITOR, 1, A, X),
        (EXIT, 1, X), (ARM, 1, A, MAX, MAX), (STEP, 1)]

    # All linear extensions of two ordered chains. One reply, monitor,
    # target exit, and return path. MOVE can be disabled and is retried.
    for i, slots in enumerate(itertools.combinations(range(7), 3)):
        left = iter([(MONITOR, 1, A, B), (MOVE, 1), (ARM, 1, A, 0, MAX)])
        right = iter([(SEND, 2, B, A, 9, 5), (EXIT, 2, B), (MOVE, 2), (MOVE, 2)])
        yield f"exit-{i}", 1, [
            *(next(left if k in slots else right) for k in range(7)),
            (MOVE, 2), (MOVE, 2), (STEP, 1), (ARM, 1, A, 0, MAX), (STEP, 1)]

    # Exhaust all placements of three additional actions relative to the
    # ordered admission chain, including equal-time receive vs timeout races.
    for i, order in enumerate(itertools.permutations(range(5))):
        if order.index(0) > order.index(1):
            continue
        ops = [(SEND, 1, A, B, 4, 1), (MOVE, 1), (SEND, 2, Y, B, 4, 2),
               (CLOCK, 2, 1), (STEP, 2)]
        yield f"race-{i}", 2, [
            (ARM, 2, B, 0, 1), *(ops[k] for k in order), (STEP, 2),
            (ARM, 2, B, 0, 1), (STEP, 2), (ARM, 2, B, 0, 1), (STEP, 2)]

    for i, script in enumerate(graph.scripts):
        yield f"edge-{i}", 1, script

    for seed in range(192):
        rng = random.Random(seed)
        commands = []
        for tick in range(128):
            side = rng.choice((1, 2))
            p = rng.choice((A, X) if side == 1 else (B, Y))
            q = rng.choice((A, B, X, Y))
            op = rng.choice([SEND] * 4 + [ARM, ARM, STEP, STEP, MOVE, MOVE, MOVE, MONITOR, CLOCK])
            if tick in (80, 110):
                op = EXIT
            if tick == 100 and seed % 2:
                op = CUT
            args = {MOVE: (rng.choice([0, 0, 0, 0, 1, 2, 3, 4, 5]),),
                    CLOCK: (tick,), MONITOR: (p, q), EXIT: (p,),
                    SEND: (p, q, rng.randrange(1, 4), rng.getrandbits(64)),
                    ARM: (p, rng.choice([0, 1, 2, MAX]), rng.choice([0, tick + 1, MAX]))}
            commands.append((op, side, *args.get(op, ())))
        yield f"seed-{seed}", 1 + seed % 4, commands


def pack(cmd):
    return COMMAND.pack(*cmd, *([0] * (6 - len(cmd))))


def corpus(name, graph):
    tape = bytearray()
    rows = []
    for case, capacity, script in cases(graph):
        if name and name != case:
            continue
        nodes = (Model(1, capacity), Model(2, capacity))
        tape.extend(pack((0, 0, capacity)))
        begin = len(rows)
        for i, cmd in enumerate(START + script):
            tape.extend(pack(cmd))
            rows.append((case, i, cmd, apply(nodes, cmd)))
        if case.startswith("exit-"):
            delivered = [r for _, _, cmd, r in rows[begin:] if cmd[0] == STEP]
            if [r[1] for r in delivered] != [1, 3] or delivered[1][5] not in (1, 2):
                raise RuntimeError(f"unexpected monitor outcome {case}")
        if case.startswith("race-"):
            outcomes = [r for _, _, cmd, r in rows[begin:] if cmd[0] == STEP]
            if sorted(r[5] for r in outcomes if r[0] == OK) != [1, 2]:
                raise RuntimeError(f"loss in {case}")
    if not rows:
        raise ValueError(f"Unknown actor scenario {name}")
    return tape, rows


def validate(rows, raw):
    if len(raw) != len(rows) * ROW.size:
        raise RuntimeError(f"actor transcript length {len(raw)}, expected {len(rows) * ROW.size}")
    for (case, i, cmd, wanted), got in zip(rows, ROW.iter_unpack(raw)):
        if wanted != got:
            raise RuntimeError(f"actor {case} step {i}, command {cmd}\n"
                               f"expected {wanted}\nreceived {got}\n"
                               f"Replay with --actor-scenario {case}")


def check_actors(tmp, clever, root, name=None):
    def run(*cmd):
        subprocess.run(cmd, cwd=root, check=True, timeout=600)

    base = Path("tests/dst/actors")
    if not name:
        laws = base / "laws.clvr"
        manifest = tmp / "actors.json"
        run(clever, "test", laws)
        run(clever, "prove", laws, "-o", manifest)
        run(clever, "prove", laws, "--verify", manifest)
    binary = tmp / "actor-node"
    run(clever, "c", base / "runner.clvr", "--exe", "-o", binary)
    graph = explore()
    tape, rows = corpus(name, graph)
    raw = execute(binary, tape)
    validate(rows, raw)
    if name:
        for case, i, cmd, wanted in rows:
            print(case, i, cmd, wanted)
        return
    print(f"Actor graph: {graph.states} states, {graph.edges} edges, "
          f"{graph.disabled} disabled attempts, {graph.terminals} terminals")
    with competing_interpreter():
        if execute(binary, tape) != raw:
            raise RuntimeError("actor trace changed under GIL pressure")
    print(f"Actors: {len(set(r[0] for r in rows))} schedules, {len(rows)} native steps matched twice")
    loopback(binary)
    check_mutations(tmp, clever, root, graph, corpus, validate)


def check_mailboxes(tmp, reference):
    """Replay the serial corpus as actor traffic. Only the serial engine
    chooses dispatch order. A pending child must have a matching emission.
    """
    tape = bytearray()
    checks = []
    batches = reference.split(b"profile=")[1:]
    for batch in batches:
        key, *lines = batch.splitlines()
        records = [tuple(map(int, line.split())) for line in lines]
        destinations = {label // 3: ctx for _, label, _, ctx, *_ in records if label % 3 == 1}
        tape.extend(pack((0, 0, 64)))
        for side, count, base in ((1, len(destinations), A), (2, 3, B)):
            for i in range(count):
                tape.extend(pack((SPAWN, side)))
                checks.append((key, -1, (base + i,)))
        for tick, label, _, context, payload, before, after, child in records:
            packet, phase = divmod(label, 3)
            dest = destinations[packet]
            owner = B + dest
            if phase:
                if context != dest or tick >= 1 << 32:
                    raise RuntimeError(f"invalid destination or tick {key} {label}")
                sender = A + packet if phase == 1 else owner
                tape.extend(pack((ARM, 2, owner, label, MAX)))
                checks.append((key, label, (OK,)))
                tape.extend(pack((STEP, 2)))
                checks.append((key, label, (OK, 1, sender, owner, label,
                                            (tick << 32) | payload, 0)))
            if child != MAX:
                if child >= 1 << 32 or phase == 2:
                    raise RuntimeError(f"invalid child {key} {label}")
                side, src = (1, A + packet) if phase == 0 else (2, owner)
                tape.extend(pack((SEND, side, src, owner, label + 1, (child << 32) | payload)))
                checks.append((key, label, (OK,)))
                if side == 1:
                    tape.extend(pack((MOVE, 1)))
                    checks.append((key, label, (OK,)))
        # Capture the state before the next reset so no residual mail can hide.
        tape.extend(pack((STEP, 2)))
        checks.append((key, -2, (IDLE,)))
    raw = execute(tmp / "actor-node", tape)
    if len(raw) != len(checks) * ROW.size:
        raise RuntimeError("incomplete serial mailbox replay")
    for (key, label, expected), got in zip(checks, ROW.iter_unpack(raw)):
        if got[:len(expected)] != expected or (label == -2 and any(got[i] for i in (8, 9, 16, 17))):
            raise RuntimeError(f"actor mailbox {key!r} label={label} expected {expected}, got {got}")
    print(f"Actors: {len(batches)} serial workloads, {len(checks)} mailbox operations matched and drained")
