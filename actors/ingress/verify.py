"""Run the ingress checks in a disposable, standalone actor package."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .explore import compare


def verify_ingress(tmp, clever):
    package = Path(__file__).resolve().parents[1]
    root = tmp / "ingress-check" / "actors"
    root.mkdir(parents=True)
    shutil.copy2(package / "clever.toml", root)
    shutil.copytree(package / "src", root / "src")
    shutil.copytree(package / "ingress", root / "ingress",
                    ignore=shutil.ignore_patterns("__pycache__", "out"))

    def run(*args, **kwargs):
        return subprocess.run(args, cwd=root, timeout=180, check=True, **kwargs)

    laws = Path("ingress/tests/laws.clvr")
    manifest = root / "laws.json"
    run(clever, "test", "ingress/tests/memory.clvr")
    run(clever, "test", laws)
    run(clever, "prove", laws, "-o", manifest)
    run(clever, "prove", laws, "--verify", manifest)
    entries = json.loads(manifest.read_text())["laws"]
    names = re.findall(r"^law (\w+)\(", (root / laws).read_text(), re.M)
    proved = {e["name"] for e in entries if e["status"] == "proven (clever kernel)"}
    if set(names) != proved or not len(names) == len(entries) == len(proved) == 27:
        raise RuntimeError("incomplete ingress proof manifest")

    # The cancellation graph, reference transitions, negative controls and
    # edge-by-edge native replay all run in CleverLang.
    def explore(capacity, fault):
        result = run(clever, "run", "ingress/tests/exhaust.clvr", "exhaustive", "--target", "c",
                     str(capacity), str(fault), stdout=subprocess.PIPE,
                     env=dict(os.environ, CLEVER_THREADS="1"))
        return int(result.stdout)

    for cap, states, edges, ends in ((1, 23943, 110619, 36), (2, 21603, 100215, 30)):
        actual = explore(cap, 0)
        if actual != states * 100_000_000_000 + edges * 10_000 + ends:
            raise RuntimeError(f"cancellation graph or replay failure at capacity {cap}: {actual}")
        print(f"Cancellation capacity {cap}: {states} states, {edges} native edge replays, "
              f"{ends} drained terminals")
    for defect, witness in enumerate((103, 103, 103, 106), 1):
        if explore(1, defect) != witness:
            raise RuntimeError(f"missing cancellation counterexample {defect}")

    probe = Path("ingress/tests/probe.clvr")
    cancellation = Path("ingress/tests/cancellation.clvr")
    campaigns = [(probe, ("race", 1, 8, 0)), (probe, ("race", 2, 8, 1)),
                 (probe, ("forced", 17)), (probe, ("relay", 16)),
                 (probe, ("owner", 9)), (probe, ("windows", 0))]
    campaigns.extend((cancellation, (name, closing))
                     for name in ("abandon", "contest") for closing in (0, 1))
    for source, args in campaigns:
        run(clever, "sim", source, "--entry", args[0], "--seeds", "256", "--expect", "1",
            *map(str, args[1:]))
    defects = [(probe, "windows", arg) for arg in ("1", "2", "3")]
    defects.extend((cancellation, "stranded", arg) for arg in ("0", "1"))
    for source, name, arg in defects:
        result = subprocess.run([clever, "sim", source, "--entry", name, "--seeds", "1",
                                 "--expect", "1", arg], cwd=root, capture_output=True, timeout=20)
        if result.returncode != 1 or b"seed 0: trap: deadlock" not in result.stdout + result.stderr:
            raise RuntimeError(f"missing deadlock witness {name} {arg}: {result}")
    print(f"Ingress: {len(campaigns) * 256} seeded runs and {len(defects)} expected deadlocks")

    binary = root / "native"
    run(clever, "c", "ingress/tests/main.clvr", "--exe", "-o", binary)
    compare(binary)

    def stress(exe, workers):
        env = dict(os.environ, CLEVER_THREADS=str(workers), TSAN_OPTIONS="halt_on_error=1")
        result = run(exe, input=bytes(32), stdout=subprocess.PIPE, env=env)
        if result.stdout != b"passed\n":
            raise RuntimeError(f"{exe} with {workers} workers: {result.stdout!r}")
        print(f"Ingress: {exe.name} passed with {workers} executor thread(s)")

    for threads in (1, 4, 16):
        stress(binary, threads)
    # Instrument both the generated application and the matching executor.
    for sanitizer in ("address,undefined", "thread"):
        instrumented = root / sanitizer
        run("clang", "-std=c11", "-pthread", "-g", "-O1", "-fno-omit-frame-pointer",
            "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all", "-Inative.rt",
            "native.c", "native.rt/clever_rt.c", "-o", instrumented)
        stress(instrumented, 4)
