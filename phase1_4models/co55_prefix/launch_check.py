"""Verify the B-only recovery, carry both ledgers and bind the direct instruction."""

import base64
import hashlib
import os
import subprocess

import checks
import replay
from checks import core, here, receipts, save

read = core.load
assert __debug__ and not os.getenv("SSY_AUTH_FILE")
core.verify()
checks.verify_pins("B")
assert replay.simulate() == read(here / "simulation.json")
for folder in ["gcd-B-workpoint", "gcd-B-explore"]:
    subprocess.run(
        ["sha256sum", "--quiet", "-c", "FINAL_SHA256SUMS"],
        cwd=here.parent / folder,
        check=True,
    )
for filename, count in [("prefix-tests.log", 10), ("transport.log", 5)]:
    s = (here / filename).read_text()
    assert "Ran " + str(count) + " tests" in s and s.strip().endswith("OK")
trial = here / "dry1/raw/attempts" / read(here / "dry1/binding.json")["attempt"]
source = read(here / "overlay/source.json")
assert read(trial / "restored.json")["restored"] == source["members"]
assert read(trial / "restored.json")["previous"] == source["identity"]["attempt"]
assert read(here / "checked.json")["score"]["sealed"]
r1, r2 = [read(here / f"dry1/result-{i}.json") for i in (1, 2)]
assert r1["observed"] == checks.channel.MODEL and r1["max_output"] == 32768
assert r1["context_sha256"] == r2["prefix_sha256"] and r2["anchor_seq"] == 1
assert r2["input_limit"] < r2["input_bytes"] + 4096
point = read(here / "dry1/boundary-1.json")["point"]
path = trial / "recovery" / (point + ".point")
assert receipts.pin(path) == point
files = read(path)["files"]
assert len(source["members"]) == 10
for k, sha in source["members"].items():
    assert hashlib.sha256(base64.b64decode(files[k], validate=True)).hexdigest() == sha
assert not (here / "B").exists() and not any((here / "attempts").iterdir())
consent = read(here / "consent.json")
assert (
    consent["decision"] == "解决长上下文预留问题，再从最新断点继续"
    and not consent["additional_cny"]
)
record = dict(
    experiment="gcd-B-prefix",
    authority="project_owner_direct",
    independent_review=False,
    official=False,
    approved=True,
    new_cny=0,
    old_pair_cny=100,
    old_slot_cny=48,
    available_slot_micro=17210488,
    available_pair_micro=56927893,
    model=checks.channel.MODEL,
    concurrency=1,
    automatic_paid_retries=False,
    consent_sha256=receipts.pin(here / "consent.json"),
    scope_sha256=receipts.pin(here / "scope.json"),
    offline_pin=receipts.pin(here / "checked.json"),
    estimate_pin=receipts.pin(here / "simulation.json"),
)
if not checks.grant_file.exists():
    save(checks.grant_file, record)
else:
    assert read(checks.grant_file) == record
checks.history("B")
print(
    "READY recovered",
    len(source["members"]),
    "members, slot left",
    record["available_slot_micro"],
)
