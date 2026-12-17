"""Run actor conformance in a temporary copy of this package."""
import argparse
import os
from pathlib import Path
import shutil
import tempfile

from conformance.check import check_actors


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--scenario", help="replay one named native trace")
    group.add_argument("--beam", action="store_true", help="also require a live Erlang comparison")
    args = cli.parse_args()
    clever = os.environ.get("CLEVER") or shutil.which("clever") or str(Path.home() / ".clever/bin/clever")
    with tempfile.TemporaryDirectory(prefix="actor-check-") as directory:
        check_actors(Path(directory), str(Path(clever).absolute()) if "/" in clever else clever,
                     args.scenario, args.beam)
