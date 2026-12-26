"""Compare GDSII stream bytes, ignoring only BGNLIB and BGNSTR time fields."""

import sys
from hashlib import sha256
from pathlib import Path


def inspect(file):
    blob = file.read_bytes()
    start = 0
    counts = {1: 0, 5: 0}
    layout = sha256()
    while start < len(blob):
        head = blob[start : start + 4]
        assert len(head) == 4
        n = int.from_bytes(head[:2], "big")
        assert n >= 4 and n % 2 == 0 and start + n <= len(blob)
        if head[2] in counts:
            assert head[3] == 2 and n == 28
            counts[head[2]] += 1
            layout.update(head + bytes(1) * 24)
        else:
            layout.update(blob[start : start + n])
        start += n
    assert counts[1] == 1 and counts[5] > 0 and head[2] == 4
    return dict(
        raw=sha256(blob).hexdigest(),
        without_dates=layout.hexdigest(),
        cells=counts[5],
        bytes=len(blob),
    )


if __name__ == "__main__":
    for f in sys.argv[1:]:
        print(inspect(Path(f)))
