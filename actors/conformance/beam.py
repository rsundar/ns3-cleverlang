"""Compare the shared contract with a live OTP VM, independently of the Python model."""
import itertools
import os
from pathlib import Path
import subprocess
import tempfile

from .check import ROW, START, pack
from .host import execute
from .oracle import (A, X, ARM, ARM_DOWN, DATA, DEMONITOR, DOWN, EXIT, MAX,
                     MONITOR, OK, SEND, SPAWN, STEP, TIMEOUT)


def probes():
    for n in range(5):
        for tags in itertools.product((1, 2), repeat=n):
            for selectors in itertools.product((0, 1, 2), repeat=3):
                ops = [(SEND, 1, A, A, tag, i) for i, tag in enumerate(tags, 1)]
                for tag in (*selectors, 0, 0, 0, 0):
                    ops.extend([(ARM, 1, A, tag, 0), (STEP, 1)])
                yield f"mail {tags} {selectors}", ops
    for queued, flush in itertools.product((0, 1), repeat=2):
        ops = [(MONITOR, 1, A, X)]
        if queued:
            ops.append((EXIT, 1, X))
        ops.append((DEMONITOR, 1, A, 1, flush))
        if not queued:
            ops.append((EXIT, 1, X))
        yield f"withdraw {queued} {flush}", ops + [(ARM_DOWN, 1, A, 1, 0), (STEP, 1)] * 2
    yield "order", [(MONITOR, 1, A, X), (SEND, 1, X, A, 1, 7), (EXIT, 1, X),
                    (ARM, 1, A, 0, MAX), (STEP, 1), (ARM, 1, A, 0, MAX), (STEP, 1),
                    (MONITOR, 1, A, X), (ARM, 1, A, 0, MAX), (STEP, 1)]
    yield "correlate", [(SPAWN, 1), (MONITOR, 1, A, X), (MONITOR, 1, A, X + 1),
                        (EXIT, 1, X), (EXIT, 1, X + 1),
                        (ARM_DOWN, 1, A, 2, 0), (STEP, 1), (ARM_DOWN, 1, A, 1, 0),
                        (STEP, 1), (ARM_DOWN, 1, A, 2, 0), (STEP, 1)]


def compare_beam(binary, base):
    with tempfile.TemporaryDirectory() as directory:
        source = Path(base).resolve() / "actor_probe.erl"
        subprocess.run([os.environ.get("ERLC", "erlc"), "-Werror", str(source)],
                       cwd=directory, check=True, timeout=30)
        output = subprocess.check_output(
            [os.environ.get("ERL", "erl"), "-noshell", "-noinput", "-pa", directory,
             "-s", "actor_probe", "run", "-s", "init", "stop"],
            cwd=directory, timeout=30, text=True)
    version, *lines = output.splitlines()
    cases = list(probes())
    if not version.startswith("OTP ") or len(lines) != len(cases) or len(cases) != 843:
        raise RuntimeError(f"invalid probe transcript {version} with {len(lines)} cases")
    tape = b"".join(pack(cmd) for _, script in cases
                    for cmd in [(0, 0, 4), *START, *script])
    rows = ROW.iter_unpack(execute(binary, tape))
    for (name, ops), line in zip(cases, lines):
        result = []
        ref = 0
        for cmd in START + ops:
            row = next(rows)
            if cmd[0] == ARM_DOWN:
                ref = cmd[3]
            if cmd[0] == DEMONITOR:
                result.append(row[0])
            elif cmd[0] == STEP:
                if row[0] not in (OK, TIMEOUT) or (ref and row[0] == OK and row[6] != ref):
                    raise RuntimeError(f"{name} invalid receive {row}")
                if row[0] == TIMEOUT:
                    result.append(0)
                elif row[1] == DATA:
                    result.append(10 * row[4] + row[5])
                elif row[1] == DOWN:
                    result.append(row[5])
                else:
                    raise RuntimeError(f"{name} unknown signal {row}")
            elif cmd[0] in (ARM, ARM_DOWN, EXIT, SEND) and row[0] != OK:
                raise RuntimeError(f"{name} setup failed at {cmd}: {row}")
        if result != list(map(int, line.split())) or row[8] or row[10] or row[11]:
            raise RuntimeError(f"{name} native {result}, BEAM {line}, final row {row}")
    if next(rows, None) is not None:
        raise RuntimeError("trailing rows in native probe")
    print(f"Actors: {version}, {len(lines)} live differential cases matched")
