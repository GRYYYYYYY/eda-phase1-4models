"""Environment and argv for the pinned Claude Code client inside its host sandbox."""

MODEL = "anthropic/claude-opus-5.5"
TOOL = "mcp__eda__run"


def configure(base: str, token: str) -> dict[str, str]:
    """Return only client overrides. The caller supplies an isolated, clean environment."""
    return dict(
        ANTHROPIC_AUTH_TOKEN=token,
        ANTHROPIC_BASE_URL=base,
        ENABLE_TOOL_SEARCH="0",
        CLAUDE_CODE_MAX_RETRIES="0",
        CLAUDE_CODE_DISABLE_NONSTREAMING_FALLBACK="1",
        CLAUDE_CODE_NONSTREAMING_TIMEOUT_RETRIES="0",
        CLAUDE_CODE_MAX_OUTPUT_TOKENS="32768",
        API_TIMEOUT_MS="600000",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",
        MCP_TOOL_TIMEOUT="57600000",
    )


def cmd(binary: str, mcp: str) -> list[str]:
    return [
        binary,
        "--bare",
        "--print",
        "--model", MODEL,
        "--effort", "high",
        "--no-session-persistence",
        "--verbose",
        "--output-format", "stream-json",
        "--permission-mode", "dontAsk",
        "--tools", "",
        "--strict-mcp-config",
        "--mcp-config", mcp,
        "--allowedTools", TOOL,
    ]
