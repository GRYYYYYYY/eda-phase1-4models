"""Fixture-only seed. Do not load any historical design or reference."""

from work_checkpoint import atomic, encode


def restore(out, slot):
    assert slot["run_id"] == "p1v2-gcd-CO55-r1-B" and slot["route"] == "CO55"
    atomic(out / "restored.json", encode(dict(temporary={}, fixture=True)))
