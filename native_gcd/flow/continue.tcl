source /app/pdk/setup.tcl
edb_read_libs
read_db $::env(PROBE_ODB)
read_sdc /app/constraint.sdc
source $::env(PLATFORM_DIR)/setRC.tcl
set_propagated_clock [all_clocks]
estimate_parasitics -placement
report_worst_slack -max
write_db out/probe/continued.odb
puts "CONTINUE_OK"
