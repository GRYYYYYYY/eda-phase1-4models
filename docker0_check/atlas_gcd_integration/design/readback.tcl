read_db /app/out/probe/floorplan.odb
set block [ord::get_db_block]
set n [llength [$block getInsts]]
set rows [llength [$block getRows]]
set pins [llength [$block getBTerms]]
if {[$block getName] ne "gcd" || $n < 1 || $rows < 1 || $pins != 54} {
    error "readback failed, instances=$n rows=$rows terminals=$pins"
}
puts "READBACK top=gcd instances=$n rows=$rows terminals=$pins"
