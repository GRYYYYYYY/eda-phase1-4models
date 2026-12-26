"""Run only inside the isolated host client sandbox."""

import os, sys
from pathlib import Path

if sys.argv[1] == "/claude":
    os.environ.update(
        ANTHROPIC_AUTH_TOKEN=Path("/auth").read_text().strip(),
        # Claude Code appends /v1/messages to the gateway's /api prefix.
        ANTHROPIC_BASE_URL="https://router.shengsuanyun.com/api",
        ENABLE_TOOL_SEARCH="0",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",
        MCP_TOOL_TIMEOUT="57600000",
    )
os.execv(sys.argv[1], sys.argv[1:])
