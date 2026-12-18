"""Build and check the CleverLang graph interpreter, serial oracle and proof."""
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[3]
EXPECTED = {
    "controls": 10,
    "recovery": 5981,
    "static": 175572,
    "guarded": 85302,
    "paths": 4 * sum(2**n * 3**(n - 1) for n in range(1, 7)),
    "feedback_join": 3 * 4 * 27 * 2 + 9 * 243 * 2,
    "long_events": 2 * 65536 + 65534,
}


def check_induction(required):
    lean = os.environ.get("LEAN") or shutil.which("lean")
    if not lean:
        message = "Set LEAN to a Lean 4.34.0 executable to check Equivalence.lean"
        if required:
            raise RuntimeError(message)
        print(f"SKIPPED unbounded causal proof. {message}")
        return
    if os.path.dirname(lean):
        lean = str(Path(lean).expanduser().absolute())
    proof = ROOT / "acceptance/causal"
    result = subprocess.run([lean, "-DwarningAsError=true", "Equivalence.lean"], cwd=proof,
                            check=True, stdout=subprocess.PIPE, text=True)
    print(result.stdout.strip())
    expected = {f"'Causality.{name}' depends on axioms: [propext, Classical.choice, Quot.sound]"
                for name in ("finiteEquivalence", "finiteProgress", "maximalEquivalence")}
    if not expected.issubset(result.stdout.splitlines()) or "sorryAx" in result.stdout:
        raise RuntimeError("Missing or unexpected dependencies in the causal equivalence proof")


def check_causal(tmp, clever, wave_proofs, require_lean=False):
    check_induction(require_lean)
    wave_proofs(tmp, "tests/dst/causal/laws.clvr", 12)
    source = tmp / "causal.c"
    subprocess.run([clever, "c", "tests/dst/causal/runner.clvr", "--caps=host", "-o", source],
                   cwd=ROOT, check=True)
    for name, flags in (("causal-native", ["-O2"]),
                        ("causal-asan", ["-O1", "-fsanitize=address,undefined",
                                         "-fno-sanitize-recover=all"])):
        binary = tmp / name
        subprocess.run(["clang", "-std=c11", *flags, source, "tests/dst/causal/adapter.c",
                        "-o", binary], cwd=ROOT, check=True)
        result = subprocess.run([binary], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True)
        print(name, result.stdout.strip().replace("\n", " "))
        if result.stdout.splitlines() != [f"{k}={v}" for k, v in EXPECTED.items()]:
            raise RuntimeError(f"{name} failed causal verification, expected {EXPECTED}")
