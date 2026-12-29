"""Offline excerpt of the shared rejection latch. No tool dispatch or channel."""
import os
import stat


class Stopped(ValueError):
    pass


def lock_denied(fp):
    # The book owns this empty file exclusively until close. Never truncate it on open.
    st = os.fstat(fp.fileno())
    return st.st_size != 0 or not st.st_mode & 0o200


def latch(b):
    b.blocked = True
    # No directory entry or payload allocation. The descriptor predates ingress.
    try:
        fd = b.lock.fileno()
    except (AttributeError, ValueError):
        return
    try:
        os.ftruncate(fd, 1)
        os.fsync(fd)
    except OSError:
        try:
            os.fchmod(fd, 0o400)
            os.fsync(fd)
        except OSError:
            pass  # Other durable stops (reservation, invalid, g1) are still required.


def exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def tool_admission(out):
    """The gateway owns the original lock. Never create or change it here."""
    for name in ("g1", "g1.inflight"):
        if exists(out / name):
            raise Stopped("gateway_admission_closed")
    try:
        entry = (out / "events" / "lock").lstat()
    except FileNotFoundError:
        if exists(out / "events" / "identity"):
            raise Stopped("gateway_missing_lock")
        return  # Isolated tool-only fixtures have no gateway journal.
    if (not stat.S_ISREG(entry.st_mode) or entry.st_size != 0 or
            not entry.st_mode & stat.S_IWUSR):
        raise Stopped("gateway_deny_latch")
