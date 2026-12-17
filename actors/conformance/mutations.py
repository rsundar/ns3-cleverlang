"""Sensitivity check. Compile each single defect in an isolated package copy."""
from pathlib import Path
import subprocess

from .host import execute, copy_package


# Each replacement must compile, finish normally and diverge in its witness.
FAULTS = (
    ("wrong reference", "rules", "wanted == 0u64 || wanted == actual", "true", "correlate"),
    ("skip flush", "node", "if (flush) {", "if (false) {", "correlate"),
    ("withdraw another PID", "rules", "pid == owner && ref == token", "ref == token", "withdraw"),
    ("sleep through ready mail", "rules", "receiveStatus(found, now, deadline) != IDLE",
     "deadline <= now", "wake"),
    ("lose cancellation", "node", "queueRemote(n, Signal(CANCEL, w.src, w.dst, ANY, 0u64, w.ref))",
     "// dropped request", "withdraw"),
    ("ignore selector", "node", "filter == ANY || filter == tag", "true", "select"),
    ("early timeout", "rules", "deadline <= now", "true", "select"),
    ("skip fairness", "node", "scanIndex(n.cursor, offset, n.actors.len)", "offset", "fair"),
    ("accept duplicate", "node", "seq <= last) { STALE", "seq <= last) { OK", "wire"),
    ("drop on saturation", "node", "!dataSpace(count, n.inbox.len, n.limit)) { return BLOCKED",
     "!dataSpace(count, n.inbox.len, n.limit)) { return OK", "blocked"),
    ("misreport disconnection", "node", "peer) { notifyDown(n, w, DISCONNECTED)",
     "peer) { notifyDown(n, w, NORMAL)", "cut"),
    ("reuse stale PID", "node", "return 0u64 }\n  n.actors.push", "return 0u64 }\n  "
     "if (n.actors.len > 0u64 && !n.actors[0u64].alive) { return localPid(n, 1u64) }\n  "
     "n.actors.push", "cancel"),
    ("recycle credit early", "node", "n.watching.len + n.retiring.len",
     "n.watching.len", "retire"),
    ("missing cancellation reply", "node", "queueRemote(n, Signal(CANCELLED, m.dst, m.src, ANY, 0u64, m.ref))",
     "// missing response", "retire"),
    ("accept wrong session", "rules", "epoch == session && peer != local", "peer != local", "wire"),
    ("hidden wire corruption", "wire", "pushWord(b, f.signal.value)",
     "pushWord(b, f.signal.value +% 1u64)", "wire"),
    ("hidden cursor corruption", "node", "n.cursor = i + 1u64", "n.cursor = 0u64", "fair"),
    ("lose clock monotonicity", "rules", "tick >= now && tick != NEVER", "tick != NEVER", "select"),
    ("ignore old protocol", "wire", "readWord(b, 0u64) != VERSION",
     "readWord(b, 0u64) > VERSION", "old-protocol"),
)


def check_mutations(tmp, clever, root, graph, corpus, validate):
    work = tmp / "mutants"
    copy_package(root, work)
    harness = Path("conformance")
    for name, module, pattern, replacement, case in FAULTS:
        src = work / f"src/{module}.clvr"
        original = src.read_text()
        if original.count(pattern) != 1:
            raise RuntimeError(f"update actor mutation {name}")
        src.write_text(original.replace(pattern, replacement))
        binary = work / "mutant"
        subprocess.run([clever, "c", harness / "runner.clvr", "--exe", "-o", binary],
                       cwd=work, check=True, timeout=90)
        src.write_text(original)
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
