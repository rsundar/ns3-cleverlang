"""Build a clean upstream snapshot and compare its schedulers with both local APIs."""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
ENGINES = {"Map": "map", "Heap": "heap", "PriorityQueue": "pri", "Calendar": "cal"}
CASES = (("expo", 1000, 1000000), ("expo", 100000, 1000000), ("expo", 1000000, 1000000),
         ("shuffle", 1000000, 0), ("tied", 1000000, 0))
CLEVER = os.environ.get("CLEVER") or shutil.which("clever") or Path.home() / ".clever/bin/clever"


def output(*cmd):
    return subprocess.check_output(cmd, text=True, cwd=ROOT, timeout=180).strip()


def run(*cmd):
    subprocess.run(cmd, cwd=ROOT, check=True)


def build(ns3, revision, tmp):
    # ns-3 generates files under the source tree. Use only the selected commit.
    src = tmp / "upstream"
    src.mkdir()
    archive = tmp / "snapshot.tar"
    run("git", "-C", ns3, "archive", "-o", archive, revision)
    run("tar", "-xf", archive, "-C", src)
    obj = tmp / "obj"
    run("cmake", "-S", src, "-B", obj, "-G", "Ninja", "-DNS3_ENABLED_MODULES=core",
        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG",
        "-DNS3_LOG=OFF", "-DNS3_ASSERT=OFF", "-DNS3_WARNINGS_AS_ERRORS=OFF")
    run("cmake", "--build", obj, "--target", "bench-scheduler", "-j", "5")
    build_dir = src / "build"
    lib = build_dir / "lib"
    [core] = [p for p in lib.glob("libns3*-core.*") if p.suffix in (".so", ".dylib")]
    [stock] = (build_dir / "utils").glob("ns3*-bench-scheduler")
    run(CLEVER, "c", "bench/upstream.clvr", "--caps=host", "-o", tmp / "match.c")
    run("runtime/build.sh", tmp)
    run("clang", "-O2", "-c", tmp / "match.c", "-o", tmp / "match.o")
    run("clang++", "-std=c++23", "-O2", "-DNDEBUG", "-DNS3_BUILD_PROFILE_RELEASE", "-pthread",
        "-I", build_dir / "include", "bench/upstream.cc", tmp / "match.o",
        tmp / "libns3events.a", core, f"-Wl,-rpath,{lib}", "-o", tmp / "match")
    return stock, tmp / "match"


def upstream(stock, repeat):
    results = {}
    for engine, flag in ENGINES.items():
        # Bench::Run destroys the simulator after the prime. Pin the global
        # factory and calendar attribute so subsequent runs keep the choice.
        args = ["--" + flag, f"--SchedulerType=ns3::{engine}Scheduler",
                "--prec=8", f"--runs={repeat}", "--pop=100000", "--total=1000000"]
        if engine == "Calendar":
            args += ["--calrev", "--ns3::CalendarScheduler::Reverse=1"]
        lines = output(stock, *args).splitlines()
        rows = [line.split() for line in lines if line.split() and line.split()[0].isdigit()]
        if len(rows) != repeat or any(len(row) != 7 for row in rows):
            raise RuntimeError("Unexpected bench-scheduler output: " + str(lines))
        times = [round(float(r[4]) * 1000) for r in rows]
        print(f"stock {engine}: {median(times)} ms", flush=True)
        results[engine] = times
    return results


def compare(binary, repeat):
    records = []
    engines = [*ENGINES, "Clever", "Port"]
    for shape, pop, replacements in CASES:
        print(f"\n{shape}, population {pop:,}, replacements {replacements:,}", flush=True)
        samples = {name: [] for name in engines}
        # A separate warm-up for each engine. Rotate measured order and pair
        # each trial by RNG stream. Every process gets a fresh allocator.
        for trial in range(-1, repeat):
            expected = None
            stream = trial if trial >= 0 else repeat
            offset = trial % len(engines)
            for name in engines[offset:] + engines[:offset]:
                values = output(binary, name, shape, str(pop), str(replacements), str(stream))
                init, loop, total, rss, calls, tick, digest = map(int, values.split())
                if calls != (replacements + 1 if replacements else pop):
                    raise RuntimeError(f"bad callback count for {name}")
                if expected is None:
                    expected = calls, tick, digest
                if expected != (calls, tick, digest):
                    raise RuntimeError(f"trace mismatch: {name} {shape} {pop} stream {stream}")
                if trial < 0:
                    continue
                row = dict(engine=name, workload=shape, population=pop, replacements=replacements,
                           stream=stream, init_ns=init, loop_ns=loop, total_ns=total,
                           peak_bytes=rss, callbacks=calls, final_tick=tick, digest=f"{digest:016x}")
                records.append(row)
                samples[name].append(row)
        print(f"{'engine':14} {'loop ms':>10} {'total ms':>10} {'peak MiB':>10}")
        for name, rows in samples.items():
            loop, total, rss = [median(r[k] for r in rows) for k in ("loop_ns", "total_ns", "peak_bytes")]
            print(f"{name:14} {loop/1e6:10.2f} {total/1e6:10.2f} {rss/1048576:10.2f}", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ns3", type=Path, help="local ns-3 git checkout")
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--json", type=Path, help="write raw measured samples")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    ns3 = args.ns3.resolve()
    revision = output("git", "-C", ns3, "rev-parse", "--verify", args.revision + "^{commit}")
    results = dict(ns3=revision, repeat=args.repeat, system=platform.system(),
                   machine=platform.machine(), clang=output("clang++", "--version").splitlines()[0],
                   clever=output(CLEVER, "--version").splitlines()[0])
    with tempfile.TemporaryDirectory(prefix="ns3-match-") as directory:
        stock, binary = build(ns3, revision, Path(directory))
        results["stock_loop_ms"] = upstream(stock, args.repeat)
        results["samples"] = compare(binary, args.repeat)
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
