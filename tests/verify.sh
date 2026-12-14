#!/bin/sh
# Run from any directory with CleverLang on PATH, or set CLEVER to the executable.
set -eu
cd "$(dirname "$0")/.."
clever=${CLEVER:-clever}
scratch=$(mktemp -d "${TMPDIR:-/tmp}/ns3-event-tests.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT

for suite in acceptance tests; do
    entry="$suite/event_model.clvr"
    "$clever" check "$entry"
    "$clever" test "$entry"
    "$clever" prove "$entry" -o "$scratch/$suite.json"
    "$clever" prove "$entry" --verify "$scratch/$suite.json"
done

"$clever" test tests/heap.clvr
for scenario in heapTrace recycleTrace; do
    result=$("$clever" run tests/heap.clvr "$scenario" --target c)
    if [ "$result" != true ]; then
        echo "$scenario returned $result on the native C backend" >&2
        exit 1
    fi
    echo "$scenario passed on the native C backend"
done
