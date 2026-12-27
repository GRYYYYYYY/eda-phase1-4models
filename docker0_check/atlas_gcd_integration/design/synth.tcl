source /app/pdk/setup.tcl
set lib [lindex $::env(LIB_FILES) 0]
yosys read_verilog /app/src/gcd.v
yosys synth -top gcd -flatten -noabc
yosys check -assert
yosys dfflibmap -liberty $lib
yosys abc -liberty $lib
yosys hilomap -hicell {*}$::env(TIEHI_CELL_AND_PORT) -locell {*}$::env(TIELO_CELL_AND_PORT)
yosys clean -purge
yosys stat -liberty $lib
yosys write_verilog -noattr -noexpr /app/out/probe/gates.v
