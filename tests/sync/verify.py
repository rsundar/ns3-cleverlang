"""Run the bounded CleverLang models and watchdog-isolated pthread replays."""

import os
from pathlib import Path
import subprocess
import tempfile


# Keep the path through tests/ so the runtime package resolves from its manifest.
ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "tests/sync"
CLEVER = os.environ.get("CLEVER", "clever")
REPLAYS = ("313", "331", "126", "336")


def run_case(binary, *args, expect_stall=False, expect_race=False):
    command = [str(binary), *args]
    # A mutation must reach the join checkpoint before a timeout counts.
    # A build failure, assertion or crash cannot satisfy the negative control.
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=2 if expect_stall else 20, cwd=ROOT)
    except subprocess.TimeoutExpired as exc:
        log = (exc.stderr or b"").decode(errors="replace")
        if expect_stall and f"replay {args[0]} reached join" in log:
            return
        raise RuntimeError(f"Watchdog expired for {command}\n{log}") from exc

    race = "ThreadSanitizer: data race" in result.stderr
    if expect_race and race and result.returncode != 0:
        return
    if expect_stall or expect_race or race or result.returncode:
        raise RuntimeError(f"Unexpected outcome for {command} ({result.returncode})\n"
                           f"{result.stdout}{result.stderr}")


def verify():
    for model in ("handoff", "memory"):
        subprocess.run([CLEVER, "test", f"tests/sync/{model}.clvr"], cwd=ROOT, check=True)
    subprocess.run([CLEVER, "run", "tests/sync/handoff.clvr", "coverage", "--target", "c"],
                   cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(prefix="ns3-sync-") as scratch:
        for model in ("handoff", "memory"):
            entry = f"tests/sync/{model}.clvr"
            manifest = Path(scratch) / f"{model}.json"
            subprocess.run([CLEVER, "prove", entry, "-o", manifest], cwd=ROOT, check=True)
            subprocess.run([CLEVER, "prove", entry, "--verify", manifest], cwd=ROOT, check=True)
        subprocess.run(["runtime/build.sh", scratch], cwd=ROOT, check=True)
        consumer = Path(scratch) / "consumer"
        subprocess.run(["clang", "-O2", "-pthread", HERE / "consumer.c",
                        Path(scratch) / "libns3events.a", "-o", consumer], check=True)
        run_case(consumer)
        print("Production archive passed nested callback with full mailbox", flush=True)
        generated = Path(scratch) / "driver.c"
        subprocess.run([CLEVER, "c", "runtime/driver.clvr", "--caps=host", "-o", generated],
                       cwd=ROOT, check=True)
        for name, flags in (("native", []),
                            ("asan", ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]),
                            ("tsan", ["-fsanitize=thread", "-DCHECK_RACE"])):
            binary = Path(scratch) / name
            subprocess.run(["clang", "-O1", "-g", "-pthread", *flags,
                            HERE / "native.c", generated, "-o", binary], check=True)
            if name != "native":
                public_api = Path(scratch) / f"consumer-{name}"
                subprocess.run(["clang", "-O1", "-g", "-pthread", *flags, HERE / "consumer.c",
                                ROOT / "runtime/port.c", generated, "-o", public_api], check=True)
                run_case(public_api)
            for replay in (*REPLAYS, "pause", "earlier", "hard", "timed", "exhausted"):
                run_case(binary, replay)
            for count in (0, 2, 10, 20):
                run_case(binary, "stress", str(count))
            print(f"{name} passed forced handoffs and 0/2/10/20 producer checks", flush=True)
            if name == "native":
                for replay in REPLAYS:
                    run_case(binary, replay, "fault", expect_stall=True)
                print("Watchdog detected all four injected stalls", flush=True)
            elif name == "tsan":
                run_case(binary, "unsafe", expect_race=True)
                print("ThreadSanitizer detected the deliberately unordered slot access")


if __name__ == "__main__":
    verify()
