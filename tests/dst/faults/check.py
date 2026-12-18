"""Build, run and replay the CleverLang virtual fault host."""
import hashlib
import itertools
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
FIELDS = "profile seed width placement schedule transport flags mutant budget".split()
OUTCOMES = ("success", "timeout", "retries", "deadlock", "livelock", "cutoff",
            "causality", "ordering", "conservation", "isolation", "termination",
            "protocol", "starvation")
BASE = [1, 0, 4, 1, 77, 0, 1023, 0, 16384]
MUTANTS = {"early-grant": 6, "rank-swap": 7, "duplicate": 8, "stale": 9,
           "false-drain": 10, "missing-ack": 3, "livelock": 4, "starve": 12,
           "control-blocked": 3}
FIXED = {"heal": (BASE, 0), "cutoff": (BASE[:-1] + [1], 5)}
for index, (name, code) in enumerate(MUTANTS.items(), 1):
    FIXED[name] = (BASE[:7] + [index, BASE[-1]], code)
for bit, name in enumerate(("owner-loss", "manager-loss", "root-loss", "ack-loss"), 10):
    FIXED[name] = (BASE[:6] + [1 << bit, 0, BASE[-1]], 2 if bit == 13 else 1)


def output(*args, data=None):
    return subprocess.check_output(args, cwd=ROOT, text=True, input=data, timeout=240)


def build(tmp, clever, instrument=False):
    source = tmp / "faults.c"
    if not source.exists():
        output(clever, "c", HERE / "runner.clvr", "--caps=host", "-o", source)
    program = tmp / ("faults-asan" if instrument else "faults-native")
    flags = ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"] if instrument else ["-O2"]
    output("clang", "-std=c11", *flags, HERE / "adapter.c", source, "-o", program)
    return program


def encode(row):
    bounds = (2, 2**32-1, 8, 2**32-1, 2**32-1, 2**32-1, 16383, 9, 65536)
    if (len(row) != len(bounds) or any(type(v) is not int or not 0 <= v <= m for v, m in zip(row, bounds))
            or not row[2] or row[1] >= (1, 729, 2**32)[row[0]]):
        raise ValueError(f"Invalid fault plan {row}")
    return " ".join(map(str, row)) + "\n"


def parse(line):
    tag, *values = line.split()
    if tag != "end" or len(values) != 9:
        raise RuntimeError(f"Malformed campaign response {line!r}")
    return list(map(int, values))


def batch(program, rows):
    lines = output(program, data="".join(map(encode, rows))).splitlines()
    if len(lines) != len(rows):
        raise RuntimeError(f"Incomplete campaign {len(lines)}/{len(rows)}")
    return list(map(parse, lines))


def trace(program, plan):
    *events, result = output(program, "trace", data=encode(plan)).splitlines()
    return [list(map(int, line.split())) for line in events], parse(result)


def minimize(program, plan, code):
    # Greedy deletion, preserving the failure class and the injected defect.
    # Try the small two-packet fixture and zero grid before keeping a larger input.
    row = list(plan)
    for small in ([0, 0], [1, 0]):
        candidate = small + row[2:]
        if batch(program, [candidate])[0][0] == code:
            row = candidate
            break
    for i in reversed(range(14)):
        if row[6] & (1 << i):
            candidate = row.copy()
            candidate[6] ^= 1 << i
            if batch(program, [candidate])[0][0] == code:
                row = candidate
    return row


def fingerprint(clever):
    digest = hashlib.sha256()
    for folder in ("src", "runtime", "distributed", "actors", "tests/dst", "acceptance/dst"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in (".clvr", ".toml") or path == HERE / "adapter.c":
                digest.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes())
    return {"source_sha256": digest.hexdigest(), "clever": output(clever, "--version").strip(),
            "clang": output("clang", "--version").splitlines()[0]}


def artifact(program, clever, plan, reduce=False):
    events, result = trace(program, plan)
    original = plan
    if reduce and result[0]:
        plan = minimize(program, plan, result[0])
        events, result = trace(program, plan)
    waits = []
    for _, _, _, op, a, b, c in events:
        if op == 31:
            child = f"tree-{a}/node-{c}" if c < plan[2] else f"worker-{c - plan[2]}"
            waits.append([f"tree-{a}/node-{b}", child])
        elif op == 32:
            waits.append([f"worker-{b}", f"route-{a}/receipt-from-{c}"])
    return {"version": 1, "build": fingerprint(clever), "original": dict(zip(FIELDS, original)),
            "plan": dict(zip(FIELDS, plan)), "outcome": OUTCOMES[result[0]],
            "result": result, "wait_for": waits, "events": events}


def replay(program, capture):
    if capture["version"] != 1:
        raise ValueError("Unknown replay version")
    events, result = trace(program, [capture["plan"][key] for key in FIELDS])
    for index, (expected, actual) in enumerate(itertools.zip_longest(capture["events"], events)):
        if expected != actual:
            raise RuntimeError(f"Disabled or divergent choice {index}: expected {expected}, observed {actual}")
    if result != capture["result"] or OUTCOMES[result[0]] != capture["outcome"]:
        raise RuntimeError(f"Replay outcome mismatch {result}")
    return len(events)


def save(path, capture):
    path.write_text(json.dumps(capture, separators=(",", ":")) + "\n")
    print(f"Replay with python3 -B tests/dst/verify.py --fault-replay {shlex.quote(str(path))}")


def scenario(tmp, clever, case, path, record, reduce):
    binary = build(tmp, clever)
    if path:
        capture = json.loads(path.read_text())
        if fingerprint(clever) != capture["build"]:
            print("Build changed, checking each recorded transition against this checkout")
    else:
        plan, expected = FIXED[case]
        capture = artifact(binary, clever, plan, reduce)
        if capture["result"][0] != expected:
            raise RuntimeError(f"{case} expected {OUTCOMES[expected]}, got {capture['outcome']}")
        if record:
            save(record, capture)
    count = replay(binary, capture)
    print(f"Replayed {count} observations, {capture['outcome']} at host sweep {capture['result'][2]}")
    if capture["wait_for"]:
        print("Wait edges", capture["wait_for"])


def corpus(campaign_seed):
    # Changing this seed leaves the packet corpus unchanged.
    def stream(key):
        if campaign_seed == 0:
            return 0
        return int.from_bytes(hashlib.sha256(f"{campaign_seed}/{key}".encode()).digest()[:4], "little")

    mapping, schedule, faults = map(stream, ("placement", "schedule", "transport"))
    for profile, seeds in enumerate(([0], range(729), [*range(1024), 2**31, 2**32-1])):
        for seed in seeds:
            for width in (1, 2, 4, 8):
                # Separate, independently replaceable seeds for each stream.
                yield [profile, seed, width, (seed ^ mapping) % width, ((seed * 71) ^ schedule) & 0xffffffff,
                       ((seed * 29) ^ faults) & 0xffffffff, 1023, 0, 16384]


def check_faults(tmp, clever, prove, campaign_seed=0):
    prove(tmp, "acceptance/dst/recovery.clvr", 1)
    prove(tmp, "tests/dst/faults/laws.clvr", 5)
    scenarios = list(corpus(campaign_seed))
    fixed = list(FIXED.values())
    plans = scenarios + [p for p, _ in fixed]
    baseline = None
    for instrument in (False, True):
        binary = build(tmp, clever, instrument)
        graph = int(output(binary, "graph"))
        if divmod(graph, 1000) != (68, 113):
            raise RuntimeError(f"Combined graph mismatch or failed cut and operation {graph}")
        results = batch(binary, plans)
        observed = retries = copies = blocked = 0
        for i, (row, result) in enumerate(zip(plans, results)):
            code, _, steps, flags, attempts, duplicates, pressure, _, phase = result
            expected = 0 if i < len(scenarios) else fixed[i-len(scenarios)][1]
            if (code != expected or (code == 0 and phase != 3) or
                    (row[7] == 0 and code and phase != 4) or steps > row[8] or
                    (baseline is not None and result != baseline[i])):
                target = Path(tempfile.mkdtemp(prefix="fault-failure-")) / "failure.json"
                capture = artifact(binary, clever, row)
                save(target, capture)
                if code and code != expected:
                    save(target.with_name("reduced.json"), artifact(binary, clever, row, True))
                raise RuntimeError(f"{binary.name} case {i} {row}, expected {expected}, observed {result}")
            if i < len(scenarios):
                observed |= flags
                retries += attempts
                copies += duplicates
                blocked += pressure
        if observed != 1023 or min(retries, copies, blocked) == 0:
            raise RuntimeError("Incomplete fault coverage")
        baseline = results
        for row, code in FIXED.values():
            events, result = trace(binary, row)
            replay(binary, {"version": 1, "plan": dict(zip(FIELDS, row)), "events": events,
                            "result": result, "outcome": OUTCOMES[code]})
        print(f"{binary.name}: 68 cuts, 113 transitions, {len(scenarios)} serial matches, "
              f"{retries} retries, {copies} duplicates, {blocked} blocked sends, "
              f"{len(FIXED)} exact replays including {len(MUTANTS)} detected mutations")
    capture = artifact(binary, clever, FIXED["missing-ack"][0], True)
    replay(binary, capture)
    capture["events"][0][3] = 999
    try:
        replay(binary, capture)
    except RuntimeError as error:
        if "choice 0:" not in str(error):
            raise
    else:
        raise RuntimeError("Accepted an impossible replay choice")
