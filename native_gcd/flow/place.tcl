source /app/pdk/setup.tcl
edb_read_lefs
edb_read_libs
read_verilog out/probe/gates.v
link_design gcd
read_sdc constraint.sdc
source $::env(PLATFORM_DIR)/setRC.tcl
initialize_floorplan -utilization 30 -aspect_ratio 1 -core_space 6 -site $::env(PLACE_SITE)
source $::env(PLATFORM_DIR)/make_tracks.tcl
source $::env(PLATFORM_DIR)/tapcell.tcl
source $::env(PLATFORM_DIR)/pdn.tcl
pdngen
place_pins -hor_layers met3 -ver_layers met2
global_placement -density 0.55
detailed_placement
check_placement
write_db out/probe/place.odb
