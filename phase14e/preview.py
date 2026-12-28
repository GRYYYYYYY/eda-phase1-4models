"""Do not take a filename or an expected byte from the outbound request."""

import os
import re
import stat
import json
from .contract import check, h, read, put, write_once


def capture(book):
    if not book.prev:
        return
    root = book.out / "cli-files"
    if not root.is_dir():
        return
    check(not root.is_symlink(), "preview_root")
    prior = book.prev[-1]
    for key in prior["tools"]:
        record = book.out / "tools" / key
        if not (record / "completed").is_file() or (record / "preview.json").exists():
            continue
        candidates = []
        for s in root.iterdir():
            if (
                not re.fullmatch("[0-9a-f-]{36}", s.name)
                or s.is_symlink()
                or not s.is_dir()
            ):
                continue
            path = s / "tool-results"
            if path.is_symlink() or not path.is_dir():
                continue
            for f in path.iterdir():
                if re.fullmatch(r"[-\w]+\.txt", f.name) and h(f.stem.encode()) == key:
                    candidates.append(f)
        if not candidates:
            continue
        check(len(candidates) == 1, "ambiguous_preview")
        (f,) = candidates
        running = read(record / "running")
        done = read(record / "completed")
        raw = json.dumps(
            {k: done["returned"][k] for k in ("exit", "stdout", "stderr")},
            ensure_ascii=False,
        )
        with os.fdopen(
            os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as src:
            a = os.fstat(src.fileno())
            check(
                stat.S_ISREG(a.st_mode) and a.st_nlink == 1 and f.resolve() == f,
                "unsafe_preview",
            )
            body = src.read(2000001)
            check(
                os.fstat(src.fileno()).st_mtime_ns == a.st_mtime_ns
                and body == raw.encode(),
                "preview_bytes",
            )
        ref = "/home/client/.claude/projects/-work/" + f.relative_to(root).as_posix()
        check(2048 < len(body) < 1024**2 and raw.isascii(), "unknown_preview_format")
        label = f"{len(body) / 1024:.1f}KB"
        text = f"<persisted-output>\nOutput too large ({label}). Full output saved to: {ref}\n\nPreview (first 2KB):\n{raw[:2000]}\n...\n</persisted-output>"
        proof = {k: running[k] for k in ("identity", "tool", "seq", "decision")}
        write_once(record / "preview.raw", body)
        put(
            record / "preview.json",
            dict(
                **proof,
                point=done["point"],
                reference=ref,
                sha256=h(body),
                prefix_chars=2000,
                size_label=label,
                preview_label="2KB",
                rendered_sha256=h(text.encode()),
            ),
        )
