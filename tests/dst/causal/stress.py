"""Repeat seeded graph campaigns across the native port and virtual hosts."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
# Mutation or fault -> expected outcome. A cutoff never counts as a pass.
CONTROLS = {1: 7, 2: 7, 10: 8, 11: 13, 12: 5, 13: 2}
OUTCOME = ("success", "timeout", "retry exhaustion", "deadlock", "livelock",
           "cutoff", "causality", "ordering", "conservation", "isolation",
           "termination", "protocol", "starvation", "native mismatch")


def build(tmp, clever, tsan):
    src = tmp / "stress.c"
    driver = tmp / "stress-driver.c"
    for source, target in ((HERE / "stress.clvr", src), ("runtime/driver.clvr", driver)):
        subprocess.run([clever, "c", source, "--caps=host", "-o", target], cwd=ROOT, check=True)
    variants = {"native": ["-O2"],
                "asan": ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]}
    if tsan:
        variants["tsan"] = ["-O1", "-g", "-fsanitize=thread"]
    for name, flags in variants.items():
        binary = tmp / ("stress-" + name)
        subprocess.run(["clang", "-std=c11", "-pthread", *flags, HERE / "port.c", src,
                        driver, "runtime/port.c", "-o", binary], cwd=ROOT, check=True)
        yield binary


def execute(binary, cases, trace=False):
    data = "".join(f"{seed} {mode} {mutation}\n" for seed, mode, mutation in cases)
    try:
        result = subprocess.run([binary, *(["trace"] if trace else [])], input=data,
                                capture_output=True, text=True, check=True, timeout=180)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        lines = (error.stdout or b"").splitlines()
        index = 0 if trace else min(len(lines), len(cases) - 1)
        raise RuntimeError(f"{binary.name} interrupted at {cases[index]}\n{error.stderr}") from error
    if result.stderr:
        raise RuntimeError(result.stderr)
    if trace:
        return result.stdout
    rows = result.stdout.splitlines()
    if len(rows) != len(cases):
        raise RuntimeError(f"{binary.name} incomplete campaign")
    observations = []
    for case, row in zip(cases, rows):
        parts = row.split()
        if len(parts) != 15 or parts[0] != "end":
            raise RuntimeError(f"{case} malformed summary {row}")
        fields = tuple(map(int, parts[1:]))
        if fields[:3] != case:
            raise RuntimeError(f"{case} received another run's output {row}")
        status = fields[3]
        if status != CONTROLS.get(case[2], 0):
            raise RuntimeError(f"{binary.name} {case} observed {OUTCOME[status]}\n{row}\n"
                               f"Replay with --stress --stress-start {case[0]} --stress-count 1")
        observations.append(fields)
    return observations


def exact_replay(binary, seed, record):
    # A digest is only a campaign-level reproducibility check. Compare
    # complete controller tapes for the first seed of every invocation.
    direct = execute(binary, [(seed, 1, 0)], trace=True)
    actor = execute(binary, [(seed, 2, 0)], trace=True)
    if actor != execute(binary, [(seed, 2, 0)], trace=True):
        raise RuntimeError(f"Non-deterministic actor tape for seed {seed}")
    left, right = direct.splitlines(), actor.splitlines()
    if (left[:-2] != right[:-2] or left[-2].split()[3] != "51" or
            left[-2].split()[:2] + left[-2].split()[3:] != right[-2].split()[:2] + right[-2].split()[3:]):
        raise RuntimeError(f"Actor transport changed a transition for seed {seed}")
    if record:
        record.write_text(actor)


def check_stress(tmp, clever, start=0, count=256, tsan=False, record=None):
    # Keep memory and wall-time bounds per subprocess independent of corpus size.
    anchors = {}
    for binary in build(tmp, clever, tsan):
        controls = [(3, 1, mutation) for mutation in CONTROLS]
        execute(binary, controls)
        exact_replay(binary, start, record if binary.name == "stress-native" else None)
        totals = [0] * 6
        widths = set()
        observed = 0
        for begin in range(start, start + count, 64):
            seeds = range(begin, min(begin + 64, start + count))
            cases = [(s, m, 0) for s in seeds for m in range(3)]
            rows = execute(binary, cases)
            for i, row in enumerate(rows):
                seed, mode, _, _, _, sweeps, waves, events, retries, copies, blocked, width, mask, actor = row
                if (min(sweeps, waves, events, retries, copies) <= 0 or
                        width != 1 + (seed // 4 + (3 if mode else 0)) % 8 or
                        actor != int(mode == 2) or mask & 221 != 221):
                    raise RuntimeError(f"Missing exercise of workload or faults {row}")
                if mode and events != rows[i-mode][7]:
                    raise RuntimeError(f"Changed callback count at seed {seed}")
                if mode == 2 and row[3:-1] != rows[i-1][3:-1]:
                    raise RuntimeError(f"Changed delivery schedule at seed {seed}")
                if anchors.setdefault((seed, mode), row) != row:
                    raise RuntimeError(f"{binary.name} diverged at seed {seed}, mode {mode}")
                widths.add(width)
                observed |= mask
                for k, value in enumerate(row[5:11]):
                    totals[k] += value
        if count >= 32 and (widths != set(range(1, 9)) or observed != 1023):
            raise RuntimeError(f"Insufficient coverage {widths}, fault mask {observed}")
        print(f"{binary.name} seeds {start}..{start+count-1}, {3*count} distributed and "
              f"{3*count} pthread matches, {totals[2]} events per path, {totals[0]} sweeps, "
              f"{totals[1]} waves, {totals[3]} retries, {totals[4]} duplicates, "
              f"{totals[5]} blocked sends, mask {observed}, {len(CONTROLS)} controls", flush=True)
