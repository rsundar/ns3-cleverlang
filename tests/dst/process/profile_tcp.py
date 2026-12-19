"""Instrument a disposable Clever C build. No hooks in the timed benchmark."""
import os
from pathlib import Path
import re
import statistics
import subprocess

# Each endpoint is a single-threaded process. Attribute socket time to
# the innermost phase so the (exclusive) phase rows add up to elapsed time.
PHASES = ("coordinateOwners", "collect", "exchange", "relay", "commitProgram",
          "runOwner", "observe", "batch", "install", "manageGroup")
HOOKS = r"""
#include <time.h>
#include <stdio.h>
#include <unistd.h>
typedef struct { unsigned long long ns, sends, send_ns, reads, read_ns; } Meter;
static Meter meters[11];
static int current_phase;
static unsigned long long mark;
static unsigned long long wall_ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) abort();
    return (unsigned long long)t.tv_sec * 1000000000ULL + t.tv_nsec;
}
static void change_phase(int next) {
    unsigned long long now = wall_ns();
    if (current_phase) meters[current_phase].ns += now - mark;
    mark = now;
    current_phase = next;
}
static void save_meters(void) {
    char file[4096];
    if (snprintf(file, sizeof file, "%s/%ld.csv", getenv("WAVE_PROFILE"), (long)getpid()) >= sizeof file) abort();
    FILE *fp = fopen(file, "w");
    if (!fp) abort();
    for (int i = 1; i <= 10; ++i) {
        Meter m = meters[i];
        fprintf(fp, "%llu,%llu,%llu,%llu,%llu\n",m.ns,m.sends,m.send_ns,m.reads,m.read_ns);
    }
    fclose(fp);
}
static void leave_phase(int *previous) {
    change_phase(*previous);
    if (!*previous && atexit(save_meters)) abort();
}
#define PHASE(id) int previous_phase __attribute__((cleanup(leave_phase))) = current_phase; change_phase(id)
static void sent_meter(unsigned long long *start) {
    ++meters[current_phase].sends;
    meters[current_phase].send_ns += wall_ns() - *start;
}
static void read_meter(unsigned long long *start) {
    ++meters[current_phase].reads;
    meters[current_phase].read_ns += wall_ns() - *start;
}
#define METER(f) unsigned long long io_start __attribute__((cleanup(f))) = wall_ns()
"""


def instrument(src, binary):
    source = Path(src).read_text()
    # Both top-level coordinator loops share the same exclusive meter.
    for index, phase in [*enumerate(PHASES, 1), (1, "coordinateGroups")]:
        pattern = rf"(?m)^bool clv_f\d+_(?:processwaves|causal)__(?:\w+__)?{phase}\([^\n]*\) \{{"
        source, n = re.subn(pattern, lambda m: m[0] + f"\n  PHASE({index});", source)
        if n != 1:
            raise RuntimeError(f"Expected one native definition of {phase}, got {n}")
    for name, meter in (("send", "sent"), ("recv_timeout", "read")):
        pattern = rf"(?m)^uint64_t clever_net_{name}\([^\n]*\) \{{"
        source, n = re.subn(pattern, lambda m: m[0]+f"\n  METER({meter}_meter);", source)
        if n != 1:
            raise RuntimeError(f"Could not instrument {name}")
    source = source.replace("#include <stdlib.h>", "#include <stdlib.h>\n"+HOOKS, 1)
    generated = binary.with_suffix(".c")
    generated.write_text(source)
    subprocess.run(["clang", "-std=c11", "-O2", "-pthread", generated, "-o", binary], check=True)


def profile(tmp, src, simulate, case_type):
    binary = tmp/"metered"
    instrument(src, binary)
    previous = os.environ.get("WAVE_PROFILE")
    os.environ["WAVE_PROFILE"] = str(tmp)
    try:
        print("tree,workers,phase,wall_ms,send_calls,send_ms,read_calls,read_ms")
        for tree, n in [(tree, n) for tree in (False, True) for n in (1, 2, 4, 8)]:
            samples = []
            for _ in range(6):
                _, result = simulate(binary, case_type(n, 5, trace=False, tree=tree))
                rows = []
                for pid in result["pids"]:
                    file = tmp/f"{pid}.csv"
                    rows.extend(tuple(map(int, row.split(","))) for row in file.read_text().splitlines())
                    file.unlink()
                coord = rows[:5]
                coord.append(tuple(map(sum, zip(*coord))))
                workers = [row for i, row in enumerate(rows) if 5 <= i % len(PHASES) < 9]
                coord.append(tuple(map(sum, zip(*workers))))
                managers = rows[9::len(PHASES)]
                coord.append(tuple(map(sum, zip(*managers))))
                samples.append(coord)
            for i, name in enumerate(("control", *PHASES[1:5], "coordinator", "workers-summed", "managers-summed")):
                ns, sends, tx, reads, rx = [statistics.median(col) for col in
                                           zip(*(s[i] for s in samples[1:]))]
                print(f"{int(tree)},{n},{name},{ns/1e6:.3f},{sends},{tx/1e6:.3f},{reads},{rx/1e6:.3f}", flush=True)
    finally:
        if previous is None:
            os.environ.pop("WAVE_PROFILE", None)
        else:
            os.environ["WAVE_PROFILE"] = previous
