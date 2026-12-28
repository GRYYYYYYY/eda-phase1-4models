"""Serial Unix socket adapter. Only the injected test executor handles a command."""

import asyncio
import json
import time
from .contract import h as sha


class Bridge:
    def __init__(self, execute, log):
        self.execute = execute
        self.log = log
        self.guard = asyncio.Lock()
        self.start = time.monotonic()

    async def call(self, r, w):
        try:
            x = json.loads(await asyncio.wait_for(r.readline(), 5))
            if (
                set(x) != {"command"}
                or not isinstance(x["command"], str)
                or "\x00" in x["command"]
            ):
                return
            async with self.guard:
                result = await self.execute(x["command"])
                body = json.dumps(result, ensure_ascii=False).encode()
                event = dict(
                    type="tool",
                    elapsed=time.monotonic() - self.start,
                    command_sha256=sha(x["command"].encode()),
                    result_sha256=sha(body),
                    exit=result["exit"],
                    training_use="evaluation_only",
                )
                self.log(event)
                w.write(body + b"\n")
                await w.drain()
        finally:
            w.close()
