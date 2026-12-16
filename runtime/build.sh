#!/bin/sh
# Build the native embedding library with the CleverLang host capability ABI.
set -eu
cd "$(dirname "$0")/.."
clever=${CLEVER:-clever}
if ! command -v "$clever" >/dev/null 2>&1 && [ -x "$HOME/.clever/bin/clever" ]; then
    clever="$HOME/.clever/bin/clever"
fi
out=${1:-build}
mkdir -p "$out"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/ns3-library.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
"$clever" c runtime/driver.clvr --caps=host -o "$scratch/driver.c"
clang -std=c11 -O2 -pthread -Wall -Wextra -Werror -c runtime/port.c -o "$scratch/port.o"
clang -O2 -c "$scratch/driver.c" -o "$scratch/driver.o"
ar rcs "$scratch/libns3events.a" "$scratch/driver.o" "$scratch/port.o"
mv "$scratch/libns3events.a" "$out/libns3events.a"
