source /app/pdk/setup.tcl
edb_read_lefs
edb_read_libs
read_verilog /app/out/probe/gates.v
link_design gcd
read_sdc /app/constraint.sdc
initialize_floorplan -utilization 35 -aspect_ratio 1 -core_space 6 -site $::env(PLACE_SITE)
source $::env(PLATFORM_DIR)/make_tracks.tcl
set block [ord::get_db_block]
set n [llength [$block getInsts]]
if {[$block getName] ne "gcd" || $n < 1} { error "empty or wrong design" }
puts "FLOORPLAN top=gcd instances=$n"
write_db /app/out/probe/floorplan.odb
