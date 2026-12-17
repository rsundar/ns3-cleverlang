"""Compare pinned Erlang event queues with the local simulation engine."""
import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run as events

NSIME = "fc5c164272aa649541bb3895d9f4bea34f45beec"
SIM = "62f7025e93e41e2169e70ea20bf2cf7e205583dc"
CASES = {"shuffled": (65536, 65536, 0), "ordered": (65536, 65536, 1),
         "chain": (65536, 1, 0)}


def command(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=180)


def source(repo, rev, name):
    return command("git", "-C", repo, "show", f"{rev}:{name}")


def prepare(nsime, sim, tmp):
    modules = ["nsime_" + name for name in ("time", "simulator", "gbtrees_scheduler",
               "orddict_scheduler", "droptail_queue", "config", "node_list", "channel_list")]
    modules.append("plists")
    for name in modules:
        path = name + ".erl"
        (tmp / path).write_text(source(nsime, NSIME, "src/" + path))
    for name in ("types", "event", "simulator_state", "droptail_queue_state", "packet", "config_state"):
        path = "nsime_" + name + ".hrl"
        header = source(nsime, NSIME, "include/" + path)
        # OTP 29 removed two implicit type aliases. Only temporary headers change.
        header = header.replace(":: queue()", ":: queue:queue()").replace(":: gb_tree()", ":: gb_trees:tree()")
        (tmp / path).write_text(header)
    actor = source(sim, SIM, "sim-diasca/src/core/services/scheduling/class_Actor.erl")
    # Isolate two pure functions at the exact revision. No WOOPER deployment
    # or simulation startup. Do not call the seeded permutation branch.
    lines = actor.splitlines(keepends=True)
    subset = ("-module(diasca_probe).\n-export([insert_in_agenda/2, apply_reordering/2]).\n"
              + "".join(lines[4102:4137]) + "".join(lines[5278:5331]))
    (tmp / "diasca_probe.erl").write_text(subset)
    command("erlc", "-I", tmp, "-o", tmp, *sorted(tmp.glob("*.erl")), HERE / "event_probe.erl", cwd=tmp)


def departures(code):
    ids = []
    while code:
        if code % 10 in (5, 6):
            ids.append(code % 10 - 4)
        code //= 1000
    return sorted(ids)


def compare(nsime, sim, tmp):
    prepare(nsime, sim, tmp)
    command(events.CLEVER, "c", "bench/erlang/main.clvr", "--exe", "-o", tmp / "clever-rows", cwd=events.ROOT)
    reference = list(map(int, command(tmp / "clever-rows").splitlines()))
    if len(reference) != 730:
        raise RuntimeError("CleverLang serial or two-worker comparison failed")
    binary = events.build(tmp)
    erl = ["erl", "+S", "1:1", "-noshell", "-pa", tmp]
    output = command(*erl, "-s", "event_probe", "run", "-s", "init", "stop", cwd=tmp)
    records, samples = [], {}
    for line in output.splitlines():
        kind, *fields = line.split()
        if kind == "case":
            index, tree, ordered = map(int, fields)
            if index != len(records):
                raise RuntimeError(f"Unexpected row {index}")
            records.append((tree, ordered))
        elif kind == "sample":
            n, w, mode, ns, digest = map(int, fields)
            samples.setdefault((n, w, mode), []).append((ns, digest))
        else:
            raise RuntimeError(line)
    if len(records) != len(reference) or set(samples) != set(CASES.values()):
        raise RuntimeError("Incomplete nsime output")
    results = {"platform": [platform.system(), platform.machine()],
               "otp": command(*erl, "-eval", 'io:format("~s",[erlang:system_info(system_version)]),halt().').strip(),
               "emu_flavor": command(*erl, "-eval", 'io:format("~p",[erlang:system_info(emu_flavor)]),halt().').strip(),
               "clever": command(events.CLEVER, "--version").strip(),
               "clang": command("clang", "--version").splitlines()[0],
               "nsime": NSIME, "sim_diasca": SIM, "fixture": [reference[0], *records[0]],
               "grid": {}, "samples_ns": {}}
    for column, name in enumerate(("gb_trees", "orddict")):
        mismatch = [i for i in range(729) if reference[i+1] != records[i+1][column]]
        changed = [i for i in mismatch if departures(reference[i+1]) != departures(records[i+1][column])]
        delta = [len(departures(records[i+1][column])) - len(departures(reference[i+1])) for i in changed]
        results["grid"][name] = {
            "differing_traces": len(mismatch), "differing_departures": len(changed),
            "extra_departure": delta.count(1), "fewer_departures": delta.count(-1),
            "different_winner": delta.count(0), "first_seed": mismatch[0] if mismatch else None,
        }
    if (results["fixture"] != [101104105, 102106101105, 101104105] or
            results["grid"]["gb_trees"] != {
                "differing_traces": 177, "differing_departures": 177,
                "extra_departure": 117, "fewer_departures": 18,
                "different_winner": 42, "first_seed": 0,
            } or
            results["grid"]["orddict"]["differing_traces"] != 0):
        raise RuntimeError(f"Unexpected queue behavior: {results}")
    for name, case in CASES.items():
        n, w, mode = case
        if mode == 0 and w > 1 and len({((i * 2654435761) & events.MASK) % 1000003
                                       for i in range(w)}) != w:
            raise RuntimeError("The shuffled sample must be free of timestamp ties")
        expected = events.oracle(*case)
        if len(samples[case]) != 5 or any(d != expected for _, d in samples[case]):
            raise RuntimeError(f"nsime scheduling divergence in {name}")
        times = {"nsime_gb_trees": [v for v, _ in samples[case]]}
        # Native port mode 4 uses only the shuffled delay function.
        for engine, selector in [("clever_core", mode)] + ([("clever_port", 4)] if mode == 0 else []):
            times[engine] = []
            for sample in range(6):
                elapsed, _, digest = events.measure(binary, n, w, selector, False)
                if digest != expected:
                    raise RuntimeError(f"{engine} scheduling divergence in {name}")
                if sample:
                    times[engine].append(round(elapsed * n))
        results["samples_ns"][name] = {
            "events": n, "window": w, "count_and_digest": expected,
            "engines": {k: {"median": statistics.median(v), "runs": v} for k, v in times.items()},
        }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nsime", type=Path)
    parser.add_argument("sim_diasca", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="erlang-queues-") as directory:
        print(json.dumps(compare(args.nsime.resolve(), args.sim_diasca.resolve(), Path(directory)), indent=2))
