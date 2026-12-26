import os

import odb  # noqa: F401 - exercise the embedded module explicitly
import openroad as ord

tech = ord.Tech()
design = ord.Design(tech)
design.readDb(os.getenv("PROBE_ODB", "/app/out/probe/place.odb"))
block = design.getBlock()
assert block.getName() == "gcd" and len(block.getInsts()) > 0
print("PY_ODB_OK", block.getName(), len(block.getInsts()))
