"""Keep only this process's fd view for the native CLI in the offline fixture."""

import os, ctypes, sys

c = ctypes.CDLL(None, use_errno=True)


def check(n):
    if n:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))


os.makedirs("/view/self/fd")
check(c.mount(b"/proc/self/fd", b"/view/self/fd", None, 4096, None))
os.symlink("/claude", "/view/self/exe")
check(c.mount(b"/view", b"/proc", None, 4096 | 16384, None))
for i in range(41):
    check(c.prctl(24, i, 0, 0, 0))
check(c.prctl(38, 1, 0, 0, 0))
os.execv("/claude", sys.argv[1:])
