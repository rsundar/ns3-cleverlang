"""Sensitivity check. Compile each single defect in an isolated package copy."""
from pathlib import Path
import shutil
import subprocess

from step.check import execute


# Each replacement must compile, finish normally and diverge in its witness.
FAULTS = (
    ("ignore selector", "filter == ANY || filter == tag", "true", "select"),
    ("early timeout", "a.untilTick <= n.now", "true", "select"),
    ("skip fairness", "val i = (n.cursor + offset) % n.actors.len", "val i = offset", "fair"),
    ("accept duplicate", "seq <= last) { STALE", "seq <= last) { OK", "wire"),
    ("drop on saturation", "n.inbox.len >= 65536u64) { return BLOCKED",
     "n.inbox.len >= 65536u64) { return OK", "blocked"),
    ("misreport disconnection", "peer) { notifyDown(n, w, DISCONNECTED)",
     "peer) { notifyDown(n, w, NORMAL)", "cut"),
)


def check_mutations(tmp, clever, root, graph, corpus, validate):
    work = tmp / "mutants"
    shutil.copytree(root / "actors", work / "actors")
    harness = Path("tests/dst/actors")
    shutil.copytree(root / harness, work / harness)
    src = work / "actors/src/node.clvr"
    original = src.read_text()
    for name, pattern, replacement, case in FAULTS:
        if original.count(pattern) != 1:
            raise RuntimeError(f"update actor mutation {name}")
        src.write_text(original.replace(pattern, replacement))
        binary = work / "mutant"
        subprocess.run([clever, "c", harness / "runner.clvr", "--exe", "-o", binary],
                       cwd=work, check=True, timeout=90)
        tape, rows = corpus(case, graph)
        output = execute(binary, tape)
        try:
            validate(rows, output)
        except RuntimeError as error:
            if not str(error).startswith(f"actor {case} step "):
                raise
        else:
            raise RuntimeError(f"undetected actor mutation {name}")
    print(f"Actors: detected {len(FAULTS)} compiled runtime mutations")
