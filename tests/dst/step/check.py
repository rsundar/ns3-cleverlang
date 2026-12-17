"""Compile the native virtual host and check its observations against Python."""

import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager

from .baseline import EMPTY, FIELDS, MAX_STEPS, expected, scenarios

SANITIZE = ("-O1", "-fsanitize=address,undefined", "-fno-sanitize-recover=all")


@contextmanager
def competing_interpreter():
    """Apply CPU and GIL pressure only in the parent, never in the worker."""
    started = threading.Event()
    stop = threading.Event()

    def compete():
        value = 1
        started.set()
        while not stop.is_set():
            value = (value * 1664525 + 1013904223) & 0xffffffff

    original = sys.getswitchinterval()
    thread = threading.Thread(target=compete)
    thread.start()
    try:
        started.wait()
        sys.setswitchinterval(0.015)
        yield
    finally:
        stop.set()
        thread.join()
        sys.setswitchinterval(original)


def execute(binary, tape):
    # No synchronous Python callbacks, pipe backpressure or sleeps. Even a
    # stopped parent leaves the child with the complete finite input.
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
        source.write(tape)
        source.seek(0)
        subprocess.run([binary], stdin=source, stdout=output, check=True, timeout=30)
        output.seek(0)
        return output.read()


def validate(cases, transcript):
    lines = iter(transcript.decode("ascii").splitlines())
    count = 0
    for case in cases:
        for step, row in enumerate(expected(case), 1):
            actual = next(lines, "").split()
            values = list(map(str, row))
            if values != actual:
                keys = FIELDS if row[0] != "end" else ("end", "result", "released")
                diff = {k: (a, b) for k, a, b in zip(keys, values, actual) if a != b}
                raise RuntimeError(f"{case.name} step {step} expected/actual {diff or (values, actual)}"
                                   f"\nReplay with --scenario {case.name}")
            count += row[0] != "end"
    if next(lines, None) is not None:
        raise RuntimeError("Unexpected extra step")
    return count


def invalid_scripts(binary):
    poll = f"0 0 {EMPTY} {EMPTY}\n"
    for body, reason in [(poll, b"incomplete script"),
                         ("1" + poll[1:] + poll, b"virtual time"),
                         (poll * MAX_STEPS, b"poll budget")]:
        result = subprocess.run([binary], input=b"1 0\n" + body.encode(),
                                capture_output=True, timeout=10)
        if result.returncode != 2 or reason not in result.stderr:
            raise RuntimeError(f"Invalid tape did not fail as expected: {reason!r}")


def check_steps(tmp, clever, root, scenario=None, *, corpus=None, reference=None,
                compare=None, replay=False):
    def run(*cmd):
        return subprocess.run(cmd, cwd=root, check=True)

    step = tmp / "virtual.c"
    driver = tmp / "driver.c"
    for src, out in (("runtime/driver.clvr", driver), ("tests/dst/step/runner.clvr", step)):
        run(clever, "c", src, "--caps=host", "-o", out)

    def build(name, *flags):
        binary = tmp / name
        run("clang", "-std=c11", "-pthread", "-O2", *flags, "tests/dst/step/host.c",
            driver, step, "-o", binary)
        return binary

    if not replay:
        check_scripts(build, scenario)
    if corpus is not None:
        for mode in ("NS3_DEFAULT", "NS3_REALTIME", "NS3_HARD_LIMIT"):
            target = build(mode, "-DDST_CORPUS", f"-DDST_PORT_MODE={mode}",
                           "tests/dst/native.c", tmp / "tests.c")
            compare(target, "native", corpus, reference)
        print("DST steps: default, realtime and zero-jitter hard modes matched the serial corpus")


def check_scripts(build, scenario):
    cases = [c for c in scenarios() if scenario is None or c.name == scenario]
    if not cases:
        raise ValueError(f"Unknown scenario {scenario!r}")
    binary = build("step")
    # Reject unexpected real clock reads and blocking condition-variable waits.
    imports = subprocess.check_output(["nm", "-u", binary], text=True)
    for symbol in ("clock_gettime", "gettimeofday", "nanosleep", "pthread_cond_wait",
                   "pthread_cond_timedwait"):
        if symbol in imports:
            raise RuntimeError(f"Virtual worker unexpectedly imports {symbol}")
    tape = "".join(c.encode() for c in cases).encode("ascii")
    rows = execute(binary, tape)
    count = validate(cases, rows)
    if scenario:
        print(" ".join(FIELDS))
        print(rows.decode(), end="")
        return
    with competing_interpreter():
        repeated = execute(binary, tape)
    if repeated != rows:
        validate(cases, repeated)
        raise RuntimeError("Virtual replay changed under GIL pressure")
    # A one-tick drift in the first observation must be localized, not
    # hidden by an otherwise identical final state.
    altered = b"1 " + rows.split(b" ", 1)[1]
    try:
        validate(cases, altered)
    except RuntimeError as error:
        if "admission step 1" not in str(error) or "wall" not in str(error):
            raise
    else:
        raise RuntimeError("Undetected virtual clock drift")
    invalid_scripts(binary)
    sanitized = build("steps-asan", *SANITIZE)
    if execute(sanitized, tape) != rows:
        raise RuntimeError("Instrumented step trace diverged")
    print(f"DST steps: {len(cases)} scripts, {count} transitions matched Python, "
          "GIL-stressed replay and ASan/UBSan", flush=True)
