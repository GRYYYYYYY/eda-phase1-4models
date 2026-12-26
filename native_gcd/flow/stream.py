"""KLayout batch script for the routed DEF, using the scene's technology file."""

from pathlib import Path

import pya

root = Path("/app/out/probe")
tech = pya.Technology()
tech.load("/app/pdk/sky130hd.lyt")
options = tech.load_layout_options
options.lefdef_config.lef_files = [
    "/app/pdk/lef/sky130_fd_sc_hd.tlef",
    "/app/pdk/lef/sky130_fd_sc_hd_merged.lef",
]
layout = pya.Layout()
layout.read(str(root / "route.def"), options)
top = layout.cell("gcd")
assert top is not None
used = [c.name for c in layout.each_cell() if c.name.startswith("sky130_fd_sc_hd__")]
assert used
for name in used:
    layout.cell(name).clear()
layout.read("/app/pdk/gds/sky130_fd_sc_hd.gds")
assert all(not layout.cell(name).is_empty() for name in used)
out = pya.Layout()
out.dbu = layout.dbu
out.create_cell("gcd").copy_tree(top)
out.write(str(root / "route.gds"))
readback = pya.Layout()
readback.read(str(root / "route.gds"))
assert readback.top_cell().name == "gcd" and not readback.top_cell().bbox().empty()
print("GDS_OK", readback.cells(), (root / "route.gds").stat().st_size)
