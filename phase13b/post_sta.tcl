# Isolated diagnostic under IC-Atlas's packaged measurement constraints.
source /app/pdk/setup.tcl
edb_read_lefs
edb_read_libs
read_db /tmp/check.odb
set block [ord::get_db_block]
if {[$block getName] ne "gcd" || [llength [$block getInsts]] < 1} {error "invalid block"}
puts "TCL_ODB_OK [$block getName] [llength [$block getInsts]]"
read_sdc /etc/ic_atlas/measure.sdc
set_propagated_clock [all_clocks]
read_spef /tmp/check.spef
if {[llength [info commands report_parasitic_annotation]]} {report_parasitic_annotation}
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
report_worst_slack -max -digits 5
report_worst_slack -min -digits 5
puts "POST_STA_DONE"
