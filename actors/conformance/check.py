"""Differential testing of the production actor API under virtual deliveries."""
import itertools
import json
import re
from pathlib import Path
import random
import struct
import subprocess

from .host import competing_interpreter, copy_package, execute
from .live import loopback
from .parking import check_parking
from .mutations import check_mutations
from .graph import explore, extra_graphs
from .refinement import snapshot, transition, project, check_projection, check_credit_coverage
from .oracle import (A, B, X, Y, MAX, Model, SPAWN, ARM, SEND, MOVE,
                     STEP, CLOCK, EXIT, CUT, MONITOR, OK, IDLE, DEMONITOR, ARM_DOWN)

COMMAND = struct.Struct("<6Q")
ROW = struct.Struct("<23Q")
START = [(SPAWN, 1), (SPAWN, 2), (SPAWN, 1), (SPAWN, 2)]


def cases(graph):
    yield "correlate", 3, [
        (MONITOR, 1, A, X), (MONITOR, 1, A, X), (SEND, 1, X, A, 3, 9),
        (EXIT, 1, X), (ARM_DOWN, 1, A, 0, 0), (ARM_DOWN, 1, A, 1, 7),
        (STEP, 1), (DEMONITOR, 1, A, 2, 0), (DEMONITOR, 1, A, 2, 1),
        (ARM, 1, A, 0, MAX), (STEP, 1), (ARM, 1, A, 0, 0), (STEP, 1)]
    yield "withdraw", 2, [
        (MONITOR, 1, A, X), (DEMONITOR, 1, X, 1, 1), (DEMONITOR, 1, A, 1, 0),
        (EXIT, 1, X), (MONITOR, 1, A, B), (MOVE, 1), (EXIT, 2, B),
        (DEMONITOR, 1, A, 2, 1), (MOVE, 2), (MOVE, 1),
        (ARM_DOWN, 1, A, 2, 0), (STEP, 1)]
    yield "wake", 2, [
        (ARM, 1, A, 2, 5), (ARM, 1, X, 1, 9), (SEND, 1, A, X, 2, 3),
        (CLOCK, 1, 4), (SEND, 1, X, A, 2, 3), (STEP, 1), (CLOCK, 1, 9), (STEP, 1)]
    # A selective receive cannot reach tag 2 behind a blocked tag 1.
    # This explicit application timeout allows the host to rearm and drain.
    yield "head-block", 2, [
        (SEND, 2, Y, B, 1, 1), (SEND, 2, Y, B, 1, 2),
        (SEND, 1, A, B, 1, 3), (SEND, 1, A, B, 2, 4), (ARM, 2, B, 2, 9),
        (MOVE, 1), (STEP, 2), (CLOCK, 2, 9), (STEP, 2),
        (ARM, 2, B, 0, MAX), (STEP, 2), (MOVE, 1),
        (ARM, 2, B, 0, MAX), (STEP, 2), (MOVE, 1),
        (ARM, 2, B, 2, MAX), (STEP, 2), (ARM, 2, B, 0, MAX), (STEP, 2)]
    yield "cross-cancel", 1, [
        (MONITOR, 1, A, B), (EXIT, 1, A), (MONITOR, 1, X, Y), (EXIT, 1, X),
        (MONITOR, 2, B, A), (EXIT, 2, B), (MONITOR, 2, Y, X), (EXIT, 2, Y),
        *((MOVE, side) for side in (1, 2) * 3)]
    yield "retire", 1, [
        (MONITOR, 1, A, B), (MOVE, 1), (EXIT, 1, A), (MOVE, 1),
        (MONITOR, 1, X, Y), (MOVE, 2, 5), (MONITOR, 1, X, Y),
        (MOVE, 1), (EXIT, 2, Y), (MOVE, 2), (ARM, 1, X, MAX, 0), (STEP, 1)]
    yield "bounds", 1, [
        (MONITOR, 1, A, 0), (MONITOR, 1, A, 3 << 32), (SEND, 1, A, 0, 1, 1),
        (SEND, 1, A, B, 0, 1), (SEND, 1, A, B, MAX, 1), (CLOCK, 1, MAX),
        (ARM, 1, A, 0, MAX), (CLOCK, 1, MAX - 1), (STEP, 1), (CLOCK, 1, 0)]
    yield "old-protocol", 1, [
        (SEND, 1, A, B, 1, 3), (MOVE, 1, 6), (MOVE, 1, 7), (MOVE, 1, 8),
        (MOVE, 1), (ARM, 2, B, 0, MAX), (STEP, 2)]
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

    # Disconnect the watcher at every pending stage of a single watch.
    # The peer can still hold an obsolete observer or a buffered reply.
    install, retire, die = (MOVE, 1), (EXIT, 1, A), (EXIT, 2, B)
    for stage, prefix in [
            ("watch", []), ("installed", [install]), ("died", [install, die]),
            ("retired", [retire]), ("cancel", [install, retire]),
            ("late", [install, retire, die]), ("ack", [install, retire, install])]:
        yield f"cut-{stage}", 1, [
            (MONITOR, 1, A, B), *prefix, (CUT, 1), (CUT, 2),
            (ARM, 1, A, MAX, 0), (STEP, 1)]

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


def corpus(name, graph, table=None, batch=None, coverage=None):
    tape = bytearray()
    rows = []
    for case, capacity, script in (cases(graph) if batch is None else batch):
        if name and name != case:
            continue
        nodes = (Model(1, capacity), Model(2, capacity))
        tape.extend(pack((0, 0, capacity, 1)))
        begin = len(rows)
        for i, cmd in enumerate(START + script):
            tape.extend(pack(cmd))
            try:
                before = project(nodes) if table and all(n.online for n in nodes) else None
                wanted = transition(nodes, cmd)
                if before is not None:
                    check_projection(table, before, nodes, cmd, wanted, coverage)
            except RuntimeError as exc:
                raise RuntimeError(f"{case} step {i}, command {cmd}: {exc}") from exc
            rows.append((case, i, cmd, wanted, snapshot(nodes[0]) + snapshot(nodes[1])))
        if case == "cross-cancel" and any(n.out or n.retiring or n.observers for n in nodes):
            raise RuntimeError("crossed monitor cancellation did not drain")
        if case.startswith("exit-"):
            delivered = [r for _, _, cmd, r, _ in rows[begin:] if cmd[0] == STEP]
            if [r[1] for r in delivered] != [1, 3] or delivered[1][5] not in (1, 2):
                raise RuntimeError(f"unexpected monitor outcome {case}")
        if case.startswith("race-"):
            outcomes = [r for _, _, cmd, r, _ in rows[begin:] if cmd[0] == STEP]
            if sorted(r[5] for r in outcomes if r[0] == OK) != [1, 2]:
                raise RuntimeError(f"loss in {case}")
    if not rows:
        raise ValueError(f"Unknown actor scenario {name}")
    return tape, rows


def validate(rows, raw):
    offset = 0
    for case, i, cmd, wanted, extra in rows:
        if offset + ROW.size > len(raw):
            raise RuntimeError(f"short actor transcript at {case} step {i}")
        got = ROW.unpack_from(raw, offset)
        offset += ROW.size
        observed = raw[offset:offset + len(extra)]
        if wanted != got or observed != extra:
            index = next((j for j, pair in enumerate(zip(extra, observed))
                          if pair[0] != pair[1]), len(observed))
            diff = "" if observed == extra else f"; state differs at byte {index}"
            raise RuntimeError(f"actor {case} step {i}, command {cmd}\n"
                               f"expected {wanted}\nreceived {got}{diff}\n"
                               f"Replay with --actor-scenario {case}")
        offset += len(extra)
    if offset != len(raw):
        raise RuntimeError(f"extra bytes in actor transcript: {len(raw) - offset}")


def credit_table(binary):
    # Read the same CleverLang transition proved by credits.clvr.
    keys = [(state, op) for state in range(256) for op in range(10)]
    tape = b"".join(pack((10, 1, state, op)) for state, op in keys)
    data = execute(binary, tape)
    if len(data) != len(keys) * ROW.size:
        raise RuntimeError("incomplete credit table")
    return {key: row[0] for key, row in zip(keys, ROW.iter_unpack(data))}


def extra_cases(graphs):
    for name, cap, graph in graphs:
        for i, script in enumerate(graph.scripts):
            yield f"{name}-{i}", cap, script


def campaigns(binary, name=None, instrumented=None):
    graph = explore()
    graphs = extra_graphs()
    # Fail on a lost edge or silent reduction in the expected state space.
    counts = [(g.states, g.edges, g.disabled, g.terminals)
              for g in [graph, *(g for _, _, g in graphs)]]
    if counts != [(200, 362, 368, 8), (1468, 3480, 0, 13), (2279, 5700, 0, 6),
                  (235, 454, 74, 20), (25, 50, 0, 0),
                  (124, 448, 1288, 2), (63, 127, 0, 2)]:
        raise RuntimeError(f"unexpected actor graph coverage {counts}")
    table = credit_table(binary)
    coverage = set()
    stream = itertools.chain(cases(graph), extra_cases(graphs))
    if name:
        stream = (case for case in stream if case[0] == name)
    ncases = steps = 0
    while True:
        batch = list(itertools.islice(stream, 256))
        if not batch:
            break
        tape, rows = corpus(None, graph, table, batch, coverage)
        raw = execute(binary, tape)
        validate(rows, raw)
        if name:
            for case, i, cmd, wanted, _ in rows:
                print(case, i, cmd, wanted)
            return
        ncases += len(batch)
        steps += len(rows)
        with competing_interpreter():
            if execute(binary, tape) != raw:
                raise RuntimeError("actor trace changed under GIL pressure")
        if instrumented:
            validate(rows, execute(instrumented, tape))
    if name:
        raise ValueError(f"Unknown actor scenario {name}")
    check_credit_coverage(table, coverage)
    for label, _, g in [("fifo", 1, graph), *graphs]:
        print(f"Actor graph {label}: {g.states} states, {g.edges} edges, "
              f"{g.disabled} disabled attempts, {g.terminals} terminals")
    print(f"Actors: {ncases} schedules, {steps} native steps and snapshots matched twice")
    return graph


def check_inventory(root, proved):
    """Fail if a production function or kernel claim lacks a matrix entry."""
    files = (root / "src").rglob("*.clvr")
    functions = {name for path in files for name in re.findall(
        r"^\s*(?:private\s+)?fun\s+(\w+)\s*\(", path.read_text(), re.M)}
    rows = (root / "verification.md").read_text().splitlines()
    documented = {item for line in rows if line.startswith("| ")
                  for item in re.findall(r"`(\w+)`", line)}
    missing = (functions | proved) - documented
    if not functions or missing:
        raise RuntimeError(f"update actor verification matrix for {sorted(missing)}")
    print(f"Actors: mapped {len(functions)} runtime functions and {len(proved)} laws")


def check_actors(tmp, clever, name=None, beam=False):
    # Exercise extraction on every run. Compiler/proof caches and generated
    # code stay in a disposable tree with no parent package or simulator.
    package = Path(__file__).resolve().parents[1]
    root = tmp / "isolated" / "actors"
    copy_package(package, root)

    def run(*cmd):
        subprocess.run(cmd, cwd=root, check=True, timeout=600)

    base = Path("conformance")
    if not name:
        from ingress.verify import verify_ingress
        check_parking()
        verify_ingress(tmp, clever)
        consumer = Path("example/consumer.clvr")
        result = subprocess.check_output([clever, "run", consumer, "exchange", "--target", "c"],
                                         cwd=root, timeout=60, text=True)
        if result.strip() != "true":
            raise RuntimeError(f"standalone consumer failed: {result}")
        print("Actors: standalone consumer passed")
        proved = set()
        for source in sorted((root / base).glob("*.clvr")):
            names = re.findall(r"^\s*law\s+(\w+)\s*\(", source.read_text(), re.M)
            if not names:
                continue
            suite = source.stem
            laws = base / source.name
            manifest = tmp / ("actor-" + suite + ".json")
            run(clever, "test", laws)
            run(clever, "prove", laws, "-o", manifest)
            run(clever, "prove", laws, "--verify", manifest)
            entries = json.loads(manifest.read_text())["laws"]
            declared = set(names)
            verified = {e["name"] for e in entries if e["status"] == "proven (clever kernel)"}
            if (len(declared) != len(names) or verified != declared or
                    len(verified) != len(entries) or proved & verified):
                raise RuntimeError(f"partial or duplicate actor proof manifest {suite}")
            proved.update(verified)
        if len(proved) != 69:
            raise RuntimeError(f"unexpected actor law count {len(proved)}")
        check_inventory(root, proved)
        print(f"Actors: {len(proved)} kernel laws verified")
    binary = tmp / "actor-node"
    run(clever, "c", base / "runner.clvr", "--exe", "-o", binary)
    if name:
        campaigns(binary, name)
        return
    # Build the same test program under the toolchain's address sanitizer.
    # Package builds expect main.clvr. Keep generated files out of the tree.
    clean = tmp / "asan-source"
    copy_package(root, clean)
    (clean / base / "runner.clvr").rename(clean / base / "main.clvr")
    out = tmp / "asan-actors"
    run(clever, "build", clean / base, "--target", "exe", "--asan",
        "--no-lock", "--no-cache", "-o", out)
    instrumented = out / "actortest"
    graph = campaigns(binary, instrumented=instrumented)
    if beam:
        from .beam import compare_beam
        compare_beam(binary, root / base)
    for exe in (binary, instrumented):
        result = subprocess.run([exe, "check", "sockets"], capture_output=True,
                                check=True, timeout=30)
        if result.stdout.strip() != b"socket checks passed":
            raise RuntimeError(f"socket or limit check failed: {result!r}")
        loopback(exe)
    print("Actors: full snapshots, boundaries, 147 socket pairs and TCP passed under ASan")
    check_mutations(tmp, clever, root, graph, corpus, validate)
