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
    if set(names) != proved or not len(names) == len(entries) == len(proved) == 16:
        raise RuntimeError("incomplete ingress proof manifest")

    probe = Path("ingress/tests/probe.clvr")
    sim = (clever, "sim", probe, "--entry")
    for args in (("race", 1, 8, 0), ("race", 2, 8, 1), ("forced", 17),
                 ("relay", 16), ("owner", 9), ("windows", 0)):
        run(*sim, args[0], "--seeds", "256", "--expect", "1", *map(str, args[1:]))
    for defect in ("1", "2", "3"):
        result = subprocess.run([*sim, "windows", "--seeds", "1", "--expect", "1", defect],
                                cwd=root, capture_output=True, timeout=20)
        if result.returncode != 1 or b"seed 0: trap: deadlock" not in result.stdout + result.stderr:
            raise RuntimeError(f"missing deadlock witness {defect}: {result}")
    print("Ingress: 1536 seeded runs and 3 expected deadlocks")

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
