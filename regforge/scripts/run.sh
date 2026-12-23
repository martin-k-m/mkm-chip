#!/usr/bin/env bash
# Generate, lint, check the header, synthesise and simulate one register map.
# usage: scripts/run.sh maps/timer.toml [outdir]      BUS=apb in front for the APB build
set -euo pipefail

[ $# -ge 1 ] || { echo "usage: $0 map.toml [outdir]" >&2; exit 2; }
root="$(cd "$(dirname "$0")/.." && pwd)"
map="$(realpath "$1")"
bus="${BUS:-simple}"
suffix=""
[ "$bus" = simple ] || suffix="_$bus"
out="${2:-$root/build/$(basename "$map" .toml)$suffix}"

PYTHONPATH="$root" python3 -m regforge "$map" -o "$out" --bus "$bus"
cd "$out"
# The register block is listed first. The C header is named after it on both buses.
top="$(basename "$(grep -m1 -v '^//' rtl.f)" .sv)"

echo "== lint: iverilog -Wall (any warning fails)"
warnings="$(iverilog -g2012 -Wall -o sim.vvp -f sim.f 2>&1)" || { echo "$warnings"; exit 1; }
[ -z "$warnings" ] || { echo "$warnings"; exit 1; }
if command -v verilator >/dev/null; then
  echo "== lint: verilator -Wall"
  verilator --lint-only -Wall -f rtl.f
else
  echo "== lint: verilator not installed, skipped"
fi

echo "== C header compiles"
echo "#include \"include/$top.h\"" | cc -std=c11 -Wall -Wextra -Werror -fsyntax-only -I. -xc -

echo "== synthesis check: yosys (Tcl script)"
yosys -q -l synth.log -c "$root/scripts/synth.tcl"
grep -E 'Number of cells|^ +\$_[A-Z]*DFF' synth.log

echo "== simulation"
vvp sim.vvp | tee sim.log
grep -q '^PASS' sim.log
