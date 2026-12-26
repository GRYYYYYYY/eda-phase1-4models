set stage route
source flow/common.tcl
set_propagated_clock [all_clocks]
extract_parasitics -ext_model_file $::env(RCX_RULES)
report_checks -path_delay max -fields {slew cap input_pins} -digits 4
report_worst_slack -max
report_worst_slack -min
