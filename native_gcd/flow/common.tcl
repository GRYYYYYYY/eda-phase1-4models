source /app/pdk/setup.tcl
edb_read_libs
read_db out/probe/$stage.odb
read_sdc constraint.sdc
source $::env(PLATFORM_DIR)/setRC.tcl
source $::env(PLATFORM_DIR)/fastroute.tcl
