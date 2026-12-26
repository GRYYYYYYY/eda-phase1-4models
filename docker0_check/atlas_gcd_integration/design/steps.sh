#!/bin/bash
# Each step is a separate Harbor exec. Keep prior work and use explicit inputs.
set -e
test "$(id -u)" = 2000
cd /app
source /OpenROAD-flow-scripts/env.sh >/dev/null
set -uo pipefail
export PLATFORM_DIR=/app/pdk
out=/app/out/probe
case "$1" in
    prepare)
        for app in iverilog vvp yosys openroad klayout; do command -v "$app"; done
        test -r "$IC_ATLAS_GLSIM_LIB"
        test -r "$PLATFORM_DIR/setup.tcl"
        test "$(cat /app/out/old-run.txt)" = keep
        test -f /app/src/previous.v
        mkdir "$out"
        openroad -version
        yosys -V
        klayout -b -v
        ;;
    rtl|repeat)
        # previous.v holds a second definition of gcd. A wildcard would mix inputs.
        test -f /app/src/previous.v
        test "$(cat /app/out/old-run.txt)" = keep
        if [ "$1" = repeat ]; then
            test -s "$out/rtl.vvp"
            test -s "$out/gates.v"
            test -s "$out/floorplan.odb"
        fi
        iverilog -g2012 -s tb -o "$out/$1.vvp" /app/src/gcd.v /app/tb/tb.sv
        vvp "$out/$1.vvp"
        ;;
    synth)
        yosys -c /app/flow/synth.tcl
        test -s "$out/gates.v"
        grep -q sky130_fd_sc_hd__ "$out/gates.v"
        ;;
    gates)
        iverilog -g2012 -DFUNCTIONAL -s tb -o "$out/netlist.vvp" \
            "$out/gates.v" "$IC_ATLAS_GLSIM_LIB" /app/tb/tb.sv
        vvp "$out/netlist.vvp"
        ;;
    floorplan|readback)
        openroad -no_init -threads 2 -exit "/app/flow/$1.tcl"
        test -s "$out/floorplan.odb"
        ;;
    *) exit 64 ;;
esac
