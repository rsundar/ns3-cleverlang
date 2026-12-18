"""Verify the serial models, actor runtime, production worker steps and GIL-independent virtual clocks."""
import argparse
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

from causal.check import check_causal
from causal.stress import check_stress
from process.check import check_processes
from faults.check import FIXED, check_faults, scenario as fault_scenario

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "actors"))
CLEVER = os.environ.get("CLEVER") or shutil.which("clever") or str(Path.home() / ".clever/bin/clever")

PROFILES = ("fixture", "grid", "random")
FIXTURE = b"0 0\n"


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def prove(tmp):
    for path in ("acceptance/dst/model", "tests/dst/model", "acceptance/dst/graph",
                 "acceptance/dst/laws"):
        run(CLEVER, "test", path + ".clvr")
    native = run(CLEVER, "run", "acceptance/dst/graph.clvr", "complete", "--target", "c",
                 capture_output=True, text=True)
    if native.stdout.strip() != "true":
        raise RuntimeError("Native graph traversal failed")
    for name in ("graph", "laws"):
        source = f"acceptance/dst/{name}.clvr"
        manifest = tmp / (name + ".json")
        run(CLEVER, "prove", source, "-o", manifest)
        run(CLEVER, "prove", source, "--verify", manifest)


def wave_proofs(tmp, source, count):
    manifest = tmp / (Path(source).parent.name + "-" + Path(source).stem + "-proof.json")
    run(CLEVER, "test", source)
    run(CLEVER, "prove", source, "-o", manifest)
    run(CLEVER, "prove", source, "--verify", manifest)
    entries = json.loads(manifest.read_text())["laws"]
    verified = {e["name"] for e in entries if e["status"] == "proven (clever kernel)"}
    if len(entries) != count or len(verified) != count:
        raise RuntimeError(f"Incomplete proof manifest for {source}")


def check_waves(tmp):
    wave_proofs(tmp, "acceptance/dst/hierarchy.clvr", 1)
    wave_proofs(tmp, "tests/dst/waves/hierarchy.clvr", 12)
    wave_proofs(tmp, "tests/dst/waves/laws.clvr", 13)
    # All placements of two sources and one destination for the small cases.
    # Random workloads use a fixed cyclic mapping at each worker count.
    placements = sum(n ** 3 for n in (1, 2, 4, 8))
    expected = [2 * placements, 729 * 2 * placements, 1026 * 2 * 4, 1756 * 4]
    witnesses = json.loads((ROOT / "tests/dst/waves/counterexamples.json").read_text())
    binary = tmp / "wave-check"
    run(CLEVER, "c", "tests/dst/waves/main.clvr", "--exe", "-o", binary)
    instrumented = tmp / "wave-asan"
    run("clang", "-std=c11", "-O1", "-g", "-pthread", "-fsanitize=address,undefined",
        "-fno-sanitize-recover=all", str(binary) + ".c", "-o", instrumented)
    for program in (binary, instrumented):
        output = run(program, stdout=subprocess.PIPE, text=True, timeout=180).stdout
        values = [int(value) for value in output.split()]
        totals = values[:4]
        # 3^4 head assignments, one seal graph and one settlement graph.
        # Each replays 260 edges and the terminal decision.
        if values[4:5] != [83 * 261]:
            raise RuntimeError(f"{program.name}: tree replay failed at {values[4:5]}")
        if values[5:6] != [sum(1 << n for n in range(1, 9))]:
            raise RuntimeError(f"{program.name}: worker subset failed at {values[5:6]}")
        values = values[6:]
        if totals != expected:
            raise RuntimeError(f"{program.name}: expected {expected}, got {totals}. "
                               "A short total is the first failing case in that profile.")
        for case in [None, *witnesses]:
            if len(values) < 5:
                raise RuntimeError("Truncated transfer graph report")
            states, edges, terminals, error, size = values[:5]
            path, values = values[5:5 + size], values[5 + size:]
            if case is None:
                if (states, edges, terminals, error, size) != (673, 1842, 2, 0, 0):
                    raise RuntimeError(f"Transfer graph {states=} {edges=} {terminals=} "
                                       f"{error=} shortest path {path}")
            elif error != 2 or path != case["path"] or size != len(path):
                raise RuntimeError(f"Expected {case}, got error {error}, path {path}")
        if values:
            raise RuntimeError("Unexpected additional graph output")
        print(f"{program.name}: {sum(totals[:3])} direct and {totals[3]} actor runs, "
              f"21663 tree replays, 510 subsets, 673 states, 1842 edges, two drained terminals, {len(witnesses)} shortest witnesses")


def build(tmp):
    run("runtime/build.sh", tmp, env=dict(os.environ, CLEVER=CLEVER))
    obj = tmp / "adapter.o"
    run("clang", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-c", "tests/dst/native.c", "-o", obj)
    for suite in ("acceptance", "tests"):
        source = tmp / (suite + ".c")
        run(CLEVER, "c", suite + "/dst/bridge.clvr", "--caps=host", "-o", source)
        run("clang", "-O2", "-pthread", obj, source, tmp / "libns3events.a", "-o", tmp / suite)


def compare(binary, mode, corpus, reference=None):
    rows = run(binary, mode, input=corpus, stdout=subprocess.PIPE, timeout=60).stdout
    if rows.count(b"profile=") != corpus.count(b"\n"):
        raise RuntimeError("Incomplete corpus")
    if reference is not None and rows != reference:
        case = b"start"
        for i, (left, right) in enumerate(itertools.zip_longest(reference.splitlines(), rows.splitlines())):
            if left and left.startswith(b"profile="):
                case = left
            if left != right:
                raise RuntimeError(f"{binary.name}/{mode} {case.decode()} line {i}: {left!r} != {right!r}")
    return rows


def negative_controls(binary):
    # Reason and first bad index must agree. A crash never counts as rejection.
    expected = {"delay": (3, 2), "swap": (3, 2), "truncate": (8, 4), "duplicate": (2, 5)}
    for i, code in enumerate([4, 3, 3, 5, 5, 6, 6, 7]):
        expected[str(i)] = (code, 2)
    for mutation, (code, index) in expected.items():
        result = subprocess.run([binary, "native", mutation], input=FIXTURE, cwd=ROOT,
                                capture_output=True, timeout=10)
        if result.returncode != 1 or f"reason={code} index={index} ".encode() not in result.stderr:
            raise RuntimeError(f"Undetected or misclassified {mutation}: {result!r}")
    print(f"Rejected {len(expected)} native mutations at the expected transition")


def verify(tmp, replay, steps=False, scenario=None):
    from step.check import check_steps
    if scenario:
        check_steps(tmp, CLEVER, ROOT, scenario)
        return
    if replay:
        profile, seed = replay
        if profile not in PROFILES or not 0 <= int(seed) < (1, 729, 2**32)[PROFILES.index(profile)]:
            raise ValueError("Expected fixture 0, grid 0..728 or random 0..4294967295")
        corpus = f"{PROFILES.index(profile)} {int(seed)}\n".encode()
    else:
        if not steps:
            prove(tmp)
            check_waves(tmp)
            check_faults(tmp, CLEVER, wave_proofs)
            check_causal(tmp, CLEVER, wave_proofs)
            check_stress(tmp, CLEVER)
            check_processes(tmp, CLEVER, wave_proofs)
            from conformance.check import check_actors
            check_actors(tmp, CLEVER)
        corpus = FIXTURE + b"".join(f"1 {i}\n".encode() for i in range(729))
        corpus += b"".join(f"2 {i}\n".encode() for i in [*range(1024), 2**31, 2**32 - 1])
    build(tmp)
    reference = compare(tmp / "acceptance", "serial", corpus)
    if not steps and not replay:
        from mailboxes import check_mailboxes
        check_mailboxes(tmp, reference)
    check_steps(tmp, CLEVER, ROOT, corpus=corpus, reference=reference, compare=compare,
                replay=bool(replay))
    if steps:
        return
    for binary, mode in (("acceptance", "serial"), ("tests", "serial"), ("tests", "native")):
        for _ in range(1 if binary == "acceptance" else 2):
            compare(tmp / binary, mode, corpus, reference)
    cases = corpus.count(b"\n")
    records = reference.count(b"\n") - cases
    print(f"DST: {cases} workload(s), {records} exact callback records "
          "matched in two processes each for reference, core and pthread port")
    if replay:
        print("tick label rank context payload prior after child")
        print(reference.decode(), end="")
        return
    negative_controls(tmp / "tests")
    generated = tmp / "driver.c"
    run(CLEVER, "c", "runtime/driver.clvr", "--caps=host", "-o", generated)
    run("clang", "-O1", "-pthread", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        "tests/dst/native.c", tmp / "tests.c", "runtime/port.c", generated, "-o", tmp / "asan")
    compare(tmp / "asan", "native", corpus, reference)
    print("DST: instrumented native runtime matched the same corpus under ASan and UBSan")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--actors", action="store_true", help="verify the general distributed actor runtime")
    actions.add_argument("--actor-scenario", help="replay one virtual actor tape")
    actions.add_argument("--waves", action="store_true", help="verify Phase 3 virtual wave scheduling")
    actions.add_argument("--processes", action="store_true", help="check real loopback event processes and failure cuts")
    actions.add_argument("--process-replay", type=Path, help="rerun a recorded TCP session and compare all frames")
    actions.add_argument("--process-profile", action="store_true", help="attribute coordinator and worker time to phases and socket operations")
    actions.add_argument("--process-bench", action="store_true", help="measure event process throughput, traffic and memory")
    actions.add_argument("--stress", action="store_true", help="compare causal graphs under faults, actor delivery and pthread execution")
    parser.add_argument("--stress-start", type=int, help="first unsigned 32-bit graph seed")
    parser.add_argument("--stress-count", type=int, help="consecutive graphs (default 256)")
    parser.add_argument("--stress-tsan", action="store_true", help="also build and run with ThreadSanitizer")
    actions.add_argument("--causal", action="store_true", help="verify Phase 4E graphs and finite equivalence (requires Lean)")
    actions.add_argument("--faults", action="store_true", help="verify Phase 4 recovery and progress")
    parser.add_argument("--fault-seed", type=int, help="change placement, scheduling and transport streams")
    actions.add_argument("--fault-case", choices=sorted(FIXED), help="run a named fault scenario")
    actions.add_argument("--fault-replay", type=Path, help="check every recorded fault transition")
    parser.add_argument("--record", type=Path, help="save a fault case, stress tape or directory of process traces")
    parser.add_argument("--minimize", action="store_true", help="reduce a failing fault case")
    actions.add_argument("--steps", action="store_true", help="run the Phase 2 baseline and corpus")
    actions.add_argument("--scenario", help="show a named virtual host trace")
    actions.add_argument("--replay", nargs=2, metavar=("PROFILE", "SEED"))
    with tempfile.TemporaryDirectory(prefix="ns3-dst-") as path:
        args = parser.parse_args()
        if args.minimize and not args.fault_case:
            parser.error("--minimize requires --fault-case")
        if args.record and not (args.fault_case or args.stress or args.processes):
            parser.error("--record requires --fault-case, --stress or --processes")
        if not args.stress and (args.stress_start is not None or args.stress_count is not None or args.stress_tsan):
            parser.error("--stress-start, --stress-count and --stress-tsan require --stress")
        if args.fault_seed is not None and not args.faults:
            parser.error("--fault-seed requires --faults")
        if args.processes or args.process_bench or args.process_replay or args.process_profile:
            if args.record and args.record.exists():
                parser.error("choose a new directory for --record")
            check_processes(Path(path), CLEVER, wave_proofs, args.record, args.process_bench, args.process_replay,
                            args.process_profile)
        elif args.stress:
            start = args.stress_start or 0
            count = 256 if args.stress_count is None else args.stress_count
            if not (0 <= start < start + count <= 2**32):
                parser.error("expected a nonempty range of unsigned 32-bit graph seeds")
            check_stress(Path(path), CLEVER, start, count, args.stress_tsan, args.record)
        elif args.causal:
            check_causal(Path(path), CLEVER, wave_proofs, require_lean=True)
        elif args.faults:
            check_faults(Path(path), CLEVER, wave_proofs, args.fault_seed or 0)
        elif args.fault_case or args.fault_replay:
            fault_scenario(Path(path), CLEVER, args.fault_case, args.fault_replay, args.record, args.minimize)
        elif args.waves:
            check_waves(Path(path))
        elif args.actors or args.actor_scenario:
            from conformance.check import check_actors
            check_actors(Path(path), CLEVER, args.actor_scenario)
        else:
            verify(Path(path), args.replay, args.steps, args.scenario)
