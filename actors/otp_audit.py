"""Check the runtime review against a specific local OTP Git tree. No build required."""
import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess

REVISION = "4a11817e5a5d17296c59884a4639e6e81ea56da3"
TABLES = {
    "process": ("erl_process.h", r"^#define ERTS_PSFLG_(\w+)\s+ERTS_PSFLG_BIT\("),
    "exit": ("erl_process.c", r"^\s*ERTS_CONTINUE_EXIT_(\w+),"),
    "signal": ("erl_proc_sig_queue.h", r"^#define ERTS_SIG_Q_OP_(?!(?:MAX|BITS|SHIFT)\b)(\w+)\s+(?:\d+|ERTS_SIG_Q_OP_MAX)\b"),
    "monitor": ("erl_monitor_link.h", r"^#define ERTS_MON_TYPE_(?!MAX\b)(\w+)\s+(?:\(\(Uint32\)|ERTS_MON_TYPE_MAX)"),
    "timer": ("erl_hl_timer.c", r"^#define ERTS_TMR_STATE_(\w+)\s+"),
    "connection": ("erl_node_tables.h", r"^\s*ERTS_DE_STATE_(\w+),?\s*$"),
    "distribution": ("dist.h", r"^\s*DOP_(\w+)\s*=\s*\d+"),
}


def audit(checkout):
    def git(*args):
        return subprocess.check_output(["git", "-C", checkout, *args], text=True)

    if git("rev-parse", "HEAD").strip() != REVISION:
        raise ValueError(f"expected OTP 29.2 at {REVISION}")
    # Read committed blobs, so generated headers cannot change the evidence.
    root = "erts/emulator/"
    files = git("ls-tree", "-r", "--name-only", REVISION, root).splitlines()
    beam = [f for f in files if f.startswith(root + "beam/")]
    tests = [f for f in files if f.startswith(root + "test/") and f.endswith("_SUITE.erl")]
    print(f"OTP inventory: {len(beam)} beam files and {len(tests)} emulator suites")
    review = Path(__file__).with_name("beam-review.md").read_text()
    rows = re.findall(r"^\| (\w+) \| ([A-Z_0-9 ]+) \| .+ \|$", review, re.M)
    if {name for name, _ in rows} != set(TABLES):
        raise ValueError("missing or unknown group in the review")
    count = 0
    for name, (filename, pattern) in TABLES.items():
        src = git("show", f"{REVISION}:{root}beam/{filename}")
        symbols = Counter(re.findall(pattern, src, re.M))
        mapped = Counter(k for kind, group in rows if kind == name for k in group.split())
        if not symbols or symbols != mapped or max(symbols.values()) != 1:
            raise ValueError(f"{name} missing {symbols - mapped}, extra {mapped - symbols}")
        print(f"{filename}: {len(mapped)} {name} entries")
        count += len(mapped)
    for path, anchor in re.findall(r"\]\(https://github.com/erlang/otp/blob/" + REVISION +
                                   r"/([^#)]+)(?:#L(\d+))?\)", review):
        src = git("show", f"{REVISION}:{path}")
        if anchor and not 1 <= int(anchor) <= len(src.splitlines()):
            raise ValueError(f"bad line in {path}")
    print(f"Mapped {count} declarations in {len(TABLES)} groups")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", help="path to a local OTP 29.2 checkout")
    audit(parser.parse_args().checkout)
