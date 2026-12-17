#!/bin/sh
# Run from any directory with CleverLang on PATH, or set CLEVER to the executable.
set -eu
cd "$(dirname "$0")/.."
clever=${CLEVER:-clever}
if ! command -v "$clever" >/dev/null 2>&1 && [ -x "$HOME/.clever/bin/clever" ]; then
    clever="$HOME/.clever/bin/clever"
fi
scratch=$(mktemp -d "${TMPDIR:-/tmp}/ns3-event-tests.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT

for suite in acceptance tests; do
    entry="$suite/event_model.clvr"
    "$clever" check "$entry"
    "$clever" test "$entry"
    "$clever" prove "$entry" -o "$scratch/$suite.json"
    "$clever" prove "$entry" --verify "$scratch/$suite.json"
    "$clever" c "$suite/trace.clvr" -o "$scratch/$suite.c"
    clang -O2 tests/trace.c "$scratch/$suite.c" -o "$scratch/$suite"
    "$scratch/$suite" > "$scratch/$suite.trace"
done
diff -u "$scratch/acceptance.trace" "$scratch/tests.trace"
echo "100 native traces of 4096 operations matched the reference scheduler"

"$clever" test tests/heap.clvr
"$clever" prove tests/heap.clvr -o "$scratch/heap.json"
"$clever" prove tests/heap.clvr --verify "$scratch/heap.json"
"$clever" test tests/reachability.clvr
for scenario in heapTrace recycleTrace mergeTrace; do
    result=$("$clever" run tests/heap.clvr "$scenario" --target c)
    if [ "$result" != true ]; then
        echo "$scenario returned $result on the native C backend" >&2
        exit 1
    fi
    echo "$scenario passed on the native C backend"
done

"$clever" check runtime/driver.clvr
"$clever" test runtime/laws.clvr
"$clever" prove runtime/laws.clvr -o "$scratch/runtime.json"
"$clever" prove runtime/laws.clvr --verify "$scratch/runtime.json"
CLEVER="$clever" python3 tests/sync/verify.py
CLEVER="$clever" python3 bench/run.py --check
CLEVER="$clever" python3 -B tests/dst/verify.py
