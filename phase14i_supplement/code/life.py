"""One official exec per tool. Linux, one trial, one invocation at a time.

exit always describes the Bash entry only (128 + signal when signalled).
ok/nonzero: entry status, no live descendants. descendant_exits are orphan
statuses observed directly by the kernel subreaper, not a pipeline aggregate.
unknown: an explicit background job was released to the official seal, a
descendant failed independently, or an invalid command was not started.
timeout: this invocation's tree was reaped or the cutoff preceded admission.
ArmExpired and Unsafe are terminal. No command is retried.
"""
import asyncio
import base64
import json
import math
import re
import shlex
import time
import zlib


class ArmExpired(Exception):
    """The official interval is closed. Leave final cleanup to the Runner."""


class Unsafe(Exception):
    """Cannot verify the trial or the fate of an admitted command."""


# Harbor 0.21.0 merges stderr into stdout and only terminates compose on
# transport timeout. Keep the two byte streams separate inside the container.
# Each frame fits Harbor's optional line reader. No workspace helper or files.
_WORKER = r'''
import base64, ctypes, fcntl, json, os, re, selectors, signal, sys, time

now = time.monotonic
me = os.getpid()
proc = '/proc/self/task/%d/children' % me
lib = ctypes.CDLL(None, use_errno=True)
# PR_SET_DUMPABLE=0 protects the frame fd from same-uid /proc access.
# PR_SET_CHILD_SUBREAPER=1 adopts even double-forked and setsid descendants.
for op, arg in ((4, 0), (36, 1)):
    if lib.prctl(op, arg, 0, 0, 0):
        raise OSError(ctypes.get_errno())

def children():
    # Docker0's kernel omits CONFIG_PROC_CHILDREN. This process is a
    # single-threaded subreaper. Only it can reap its direct children, so
    # their PIDs cannot be recycled between observing PPid and signalling.
    try:
        with open(proc) as f:
            return set(map(int, f.read().split()))
    except FileNotFoundError:
        result = set()
        for item in os.listdir('/proc'):
            if not item.isdecimal():
                continue
            try:
                with open('/proc/' + item + '/stat', 'rb') as f:
                    fields = f.read().rsplit(b')', 1)[1].split()
                if int(fields[1]) == me:
                    result.add(int(item))
            except (ProcessLookupError, FileNotFoundError):
                pass
        return result

sizes = {b'o': 0, b'e': 0}
def frame(kind, data):
    if kind in sizes:
        sizes[kind] += len(data)
    sys.stdout.buffer.write(b'@life1:' + kind + base64.b64encode(data) + b'\n')
    sys.stdout.buffer.flush()

def code(status):
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    return 128 + os.WTERMSIG(status)

sel = selectors.DefaultSelector()
def pipe(label):
    r, w = os.pipe()
    os.set_blocking(r, False)
    sel.register(r, selectors.EVENT_READ, label)
    return w

wake = pipe(b'w')
os.set_blocking(wake, False)
signal.signal(signal.SIGCHLD, lambda *_: None)
signal.set_wakeup_fd(wake)
out, err = pipe(b'o'), pipe(b'e')
jobs = bytearray()
# Only Bash itself knows which surviving PIDs are its asynchronous jobs.
# No syntax-based kill decisions. If the command replaces the trap or execs,
# missing evidence keeps descendants attached to this invocation.
async_op = re.search(r'(?<![&<>|\\])&(?![&>])', command)
if async_op:
    low = pipe(b'j')
    report = fcntl.fcntl(low, fcntl.F_DUPFD_CLOEXEC, 100)
    os.close(low)
    action = "builtin jobs -p >&%d" % report
    hook = "trap '%s' EXIT; " % action
    if '(' in command and ')' in command:
        # Parenthesized subshells have separate job tables and reset EXIT.
        # Inherit DEBUG and register EXIT once in each actual new Bash PID.
        # An explicit user replacement of either trap is left in effect.
        hook += ("__ic_atlas_job_shell=$BASHPID; set -T; "
                 "trap 'if [[ $BASHPID != \"${__ic_atlas_job_shell-}\" ]]; then "
                 "__ic_atlas_job_shell=$BASHPID; "
                 "trap \"%s\" EXIT; fi' DEBUG; " % action)
    if len((hook + command).encode()) < 131072:
        command = hook + command
else:
    report = None

def drain(event):
    fd, kind = event.fd, event.data
    try:
        chunk = os.read(fd, 32768)
    except BlockingIOError:
        return
    if not chunk:
        sel.unregister(fd)
        os.close(fd)
    elif kind == b'j':
        jobs.extend(chunk)
    elif kind in (b'o', b'e'):
        frame(kind, chunk)

def check_arm():
    if now() >= arm:
        os._exit(71)

def release_streams():
    # Bash has exited and only explicit jobs remain. Deliver every byte
    # already queued. If a job inherited an output pipe, keep a reader only
    # for that pipe so a subsequent write cannot SIGPIPE the background job.
    import array, select, termios
    poll = select.poll()
    pipes = [k for k in sel.get_map().values() if k.data in (b'o', b'e')]
    if not pipes:
        return
    for k in pipes:
        queued = array.array('i', [0])
        fcntl.ioctl(k.fd, termios.FIONREAD, queued)
        count = queued[0]
        while count:
            data = os.read(k.fd, min(count, 32768))
            if not data:
                break
            frame(k.data, data)
            count -= len(data)
        poll.register(k.fd, select.POLLIN)
    if sum(bool(m & select.POLLHUP) for _, m in poll.poll(0)) == len(pipes):
        return
    check_arm()
    if os.fork():
        return
    try:
        for fd in (0, 1, 2):
            os.close(fd)
        remaining = len(pipes)
        while remaining and now() < arm:
            for fd, _ in poll.poll(max(0, int(1000 * (arm - now())))):
                if not os.read(fd, 32768):
                    poll.unregister(fd)
                    remaining -= 1
    finally:
        os._exit(0)

check_arm()
if children():
    os._exit(72)
entry = None
if now() < end:
    entry = os.fork()
    if entry == 0:
        os.dup2(out, 1)
        os.dup2(err, 2)
        if report is not None:
            os.set_inheritable(report, True)
        signal.set_wakeup_fd(-1)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
        if now() >= end:
            os._exit(125)
        os.execv('/bin/bash', ['bash', '-c', command])
for w in (out, err, report):
    if w is not None:
        os.close(w)

entry_code = None
adopted = []
expired = entry is None
released = 0
while True:
    check_arm()
    expired |= now() >= end
    empty = False
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            empty = True
            break
        if not pid:
            break
        if pid == entry:
            entry_code = code(status)
        else:
            adopted.append(code(status))
    if empty:
        # ECHILD, including adopted descendants. Drain buffered bytes to EOF.
        if (entry is not None and entry_code is None) or children():
            os._exit(72)
        if len(sel.get_map()) == 1:
            break
    elif expired:
        # This single-threaded parent alone reaps. Direct children cannot
        # recycle their PIDs between this snapshot and the signals. Repeat
        # after reparenting, without touching any other invocation or session.
        for pid in children():
            check_arm()
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    elif entry_code is not None and report is not None:
        live = children()
        if live and live <= {int(p) for p in jobs.split() if p.isdigit()}:
            release_streams()
            released = len(live)
            break
    left = (arm if expired else end) - now()
    for event, _ in sel.select(max(0, min(left, .02 if expired else 1.0))):
        drain(event)

check_arm()
state = ('timeout' if expired else 'unknown' if released or any(adopted)
         else 'nonzero' if entry_code else 'ok')
result = dict(exit=entry_code, status=state, descendant_exits=adopted,
              background='unknown' if released else None, released=released,
              output_scope='entry' if released else 'tree',
              stream_sizes=[sizes[b'o'], sizes[b'e']],
              cleanup_verified=empty, exit_scope='entry')
receipt = json.dumps(result, separators=(',', ':')).encode()
for start in range(0, len(receipt), 32768):
    frame(b'r', receipt[start:start+32768])
'''


def _wrap(command, end, arm):
    # Compress and shell-quote once, including the payload, to avoid Bash
    # quoting expansion. Linux MAX_ARG_STRLEN also applies to Harbor's own -c.
    source = _WORKER.encode() + b'\0' + command.encode()
    data = base64.b64encode(zlib.compress(source, 1)).decode("ascii")
    boot = ("import base64,zlib;worker,raw=zlib.decompress(base64.b64decode("
            f"'{data}')).split(b'\\0',1);command=raw.decode();"
            f"end={end!r};arm={arm!r};exec(worker)")
    return "exec /usr/bin/python3 -ISB -c " + shlex.quote(boot)


def _unpack(raw):
    if raw.return_code != 0:
        raise Unsafe("container supervisor did not finish")
    streams = {"o": bytearray(), "e": bytearray()}
    receipt = bytearray()
    for line in (raw.stdout or "").splitlines():
        if not line.startswith("@life1:"):
            continue  # compose diagnostics are host data
        kind, payload = line[7], base64.b64decode(line[8:], validate=True)
        if kind in streams and not receipt:
            streams[kind].extend(payload)
        elif kind == 'r':
            receipt.extend(payload)
        else:
            raise Unsafe("unexpected output frame")
    result = json.loads(receipt) if receipt else None
    if not result or (not result["cleanup_verified"] and not (
            result["status"] == "unknown" and result["released"] > 0)):
        raise Unsafe("missing container completion proof")
    if result.pop("stream_sizes") != [len(streams["o"]), len(streams["e"])]:
        raise Unsafe("incomplete container output")
    result.update(stdout=streams["o"].decode(errors="replace"),
                  stderr=streams["e"].decode(errors="replace"))
    return result


class Tools:
    def __init__(self, environment, container_id: str, arm_deadline: float,
                 tool_seconds: float = 5400):
        if not re.fullmatch("[0-9a-f]{64}", container_id):
            raise Unsafe("invalid trial container")
        if not math.isfinite(arm_deadline) or not 0 < tool_seconds <= 5400:
            raise ValueError("invalid deadline")
        self.env = environment
        self.cid = container_id
        self.arm = float(arm_deadline)
        self.limit = float(tool_seconds)
        self._active = self._blocked = False

    def _check(self):
        if (time.monotonic() >= self.arm or self.env.agent_phase_closed
                or self.env._sealed):
            raise ArmExpired()
        if self._blocked:
            raise Unsafe("admission stopped")
        path = self.env.trial_paths.trial_dir / "isolation.json"
        if json.loads(path.read_bytes())["container_id"] != self.cid:
            raise Unsafe("trial identity mismatch")

    async def run(self, command: str):
        if self._active:
            raise Unsafe("concurrent tool")
        self._active = True
        end = min(time.monotonic() + self.limit, self.arm)
        try:
            self._check()
            if not isinstance(command, str) or "\0" in command:
                return dict(exit=None, status="unknown", stdout="", exit_scope="not_started",
                            stderr="Invalid Bash command. Not run.")
            wrapped = _wrap(command, end, self.arm) if len(command.encode()) < 131072 else None
            self._check()
            if wrapped is None or len(wrapped) >= 131072:
                return dict(exit=None, status="unknown", stdout="", exit_scope="not_started",
                            stderr="Command exceeds Linux exec argument limit. Not run.")
            left = self.arm - time.monotonic()
            if left <= 0:
                raise ArmExpired()
            if time.monotonic() >= end:
                return dict(exit=None, status="timeout", stdout="", stderr="",
                            cleanup_verified=True, exit_scope="not_started")
            # The inner execution cutoff is end. Only verified cleanup and
            # channel drainage may outlast it, never the official arm.
            budget = min(self.arm, end + 5) - time.monotonic()
            async with asyncio.timeout(left):
                raw = await self.env.exec(command=wrapped, cwd="/app", user="ic_atlas",
                                          timeout_sec=max(1, math.ceil(budget)))
            self._check()
            result = _unpack(raw)
            self._check()
            return result
        except BaseException as exc:
            self._blocked = True
            if not isinstance(exc, Exception) or isinstance(exc, ArmExpired):
                raise
            if time.monotonic() >= self.arm:
                raise ArmExpired() from None
            if isinstance(exc, Unsafe):
                raise
            raise Unsafe("unverified tool lifecycle") from None
        finally:
            self._active = False
