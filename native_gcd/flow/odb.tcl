set db out/probe/place.odb
if {[info exists ::env(PROBE_ODB)]} {set db $::env(PROBE_ODB)}
read_db $db
set block [ord::get_db_block]
if {[$block getName] ne "gcd" || [llength [$block getInsts]] < 1} {error "unexpected block"}
puts "TCL_ODB_OK [$block getName] [llength [$block getInsts]]"
if {[info exists ::env(WRITE_COPY)]} {write_db $::env(WRITE_COPY)}
