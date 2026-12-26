set stage cts
source flow/common.tcl
global_route -guide_file out/probe/guides
write_db out/probe/grt.odb
detailed_route -output_drc out/probe/route.drc -verbose 1
write_db out/probe/route.odb
write_def out/probe/route.def
