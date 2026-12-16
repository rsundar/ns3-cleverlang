"""Benchmark the production event engine and the native callback port."""

import argparse
import heapq
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CLEVER = os.environ.get("CLEVER") or shutil.which("clever") or Path.home() / ".clever/bin/clever"
MASK = (1 << 32) - 1


def build(directory):
    generated = directory / "events.c"
    binary = directory / "measure"
    subprocess.run([CLEVER, "c", "bench/events.clvr", "-o", generated], cwd=ROOT, check=True)
    subprocess.run(["runtime/build.sh", directory], cwd=ROOT, check=True)
    subprocess.run(["clang", "-O2", "-pthread", "bench/measure.c", generated,
                    directory / "libns3events.a", "-o", binary], cwd=ROOT, check=True)
    return binary


def cases(count):
    window = min(count, 65536)
    return (("shuffled", count, 0), ("ordered", count, 1), ("same tick", count, 2),
            ("remove/cancel", count, 3), ("rolling", window, 0), ("chain", 1, 0),
            ("native batch", count, 4), ("native rolling", window, 4), ("native chain", 1, 4))


def oracle(n, window, mode):
    # Independent priority queue. Registration order is also the unique label.
    def delay(label):
        if mode == 1:
            return label
        if mode == 2:
            return 1
        return ((label * 2654435761) & MASK) % 1000003

    queue = [(delay(i), i) for i in range(window) if mode != 3 or i % 5]
    heapq.heapify(queue)
    delivered = digest = 0
    following = window
    while queue:
        tick, label = heapq.heappop(queue)
        if mode == 3 and label % 7 == 0:
            continue
        delivered += 1
        digest = (digest * 65599 + label + tick) & MASK
        if following < n:
            heapq.heappush(queue, (tick + delay(following), following))
            following += 1
    return (delivered << 32) | digest


def measure(binary, n, window, mode, reserve):
    line = subprocess.check_output([binary, str(n), str(window), str(mode), str(int(reserve))],
                                   timeout=300)
    elapsed, rss, digest = map(int, line.split())
    return elapsed / n, rss / 1048576, digest


def check(binary):
    for n in (1, 9, 257, 8193):
        for name, window, mode in cases(n):
            if "rolling" in name:
                window = min(73, n)
            expected = oracle(n, window, mode)
            for reserve in (False, True):
                observed = measure(binary, n, window, mode, reserve)[2]
                if observed != expected:
                    raise RuntimeError(f"{name} {n=} {reserve=}: {observed} != {expected}")
    print("72 native runs matched independent heapq delivery counts and order digests", flush=True)


def benchmark(binary, args):
    print(f"{args.count:,} registrations, median of {args.repeat} fresh processes per case")
    print(f"{'workload':16} {'capacity':>8} {'ns/reg':>9} {'M reg/s':>9} {'peak MiB':>10} {'result':>16}")
    results = {}
    for name, window, mode in cases(args.count):
        key = (window, 0 if mode == 4 else mode)
        for reserve in (False, True):
            samples = [measure(binary, args.count, window, mode, reserve) for _ in range(args.repeat)]
            for _, _, digest in samples:
                if digest != results.setdefault(key, digest):
                    raise RuntimeError(f"inconsistent callback sequence in {name}")
                if mode != 3 and digest >> 32 != args.count:
                    raise RuntimeError(f"lost deliveries in {name}")
            ns = median(s[0] for s in samples)
            rss = median(s[1] for s in samples)
            policy = "reserved" if reserve else "grow"
            print(f"{name:16} {policy:>8} {ns:9.2f} {1000/ns:9.2f} {rss:10.2f} {digest:016x}",
                  flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--check", action="store_true", help="only run the independent oracle checks")
    options = parser.parse_args()
    if not 1000 <= options.count <= 33554432 or options.repeat < 1:
        parser.error("use 1000 to 33554432 registrations and at least one repetition")
    with tempfile.TemporaryDirectory(prefix="ns3-bench-") as scratch:
        executable = build(Path(scratch))
        check(executable)
        if not options.check:
            benchmark(executable, options)
