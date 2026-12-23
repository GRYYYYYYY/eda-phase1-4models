"""Inside client sandbox. One stdio MCP tool, no shell or credentials required."""

import json, sys, socket

TOOL = {
    "name": "run",
    "description": "Run a bash command in /app of the current offline solve container. Use this for all file reads, writes and tool executions. Returns stdout, stderr and exit status.",
    "inputSchema": {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
        "additionalProperties": False,
    },
}


def reply(req):
    m = req["method"]
    p = req.get("params", {})
    if m == "initialize":
        return dict(
            protocolVersion=p["protocolVersion"],
            capabilities={"tools": {}},
            serverInfo={"name": "eda", "version": "1"},
        )
    if m == "tools/list":
        return {"tools": [TOOL]}
    if m == "tools/call" and p["name"] == "run":
        with socket.socket(socket.AF_UNIX) as s:
            s.connect("/run/eda.sock")
            s.sendall(json.dumps(p["arguments"]).encode() + b"\n")
            result = s.makefile("rb").readline(2000000)
            return {
                "content": [dict(type="text", text=result.decode().strip())],
                "isError": not result,
            }
    if m == "resources/list":
        return {"resources": []}
    if m == "resources/templates/list":
        return {"resourceTemplates": []}
    return {}


if __name__ == "__main__":
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        try:
            out = dict(result=reply(msg))
        except Exception:
            out = dict(error={"code": -32603, "message": "tool unavailable"})
        print(json.dumps(dict(out, jsonrpc="2.0", id=msg["id"])), flush=True)
