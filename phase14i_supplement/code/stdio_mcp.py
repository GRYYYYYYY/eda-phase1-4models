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
    p=req.get("params",{})
    method=req["method"]
    if method=="initialize":
        return dict(protocolVersion=p["protocolVersion"],capabilities={"tools":{}},serverInfo={"name":"eda","version":"1"})
    if method=="tools/list":
        return {"tools":[TOOL]}
    if method in ("resources/list","resources/templates/list"):
        return {"resources" if method=="resources/list" else "resourceTemplates":[]}
    if method=="tools/call" and p.get("name")=="run":
        args=p["arguments"]
        if set(args)!={"command"} or not isinstance(args["command"],str):raise ValueError
        token=p.get("_meta",{}).get("progressToken")
        with socket.socket(socket.AF_UNIX) as s:
            s.connect("/run/eda.sock")
            s.sendall(json.dumps(args).encode()+b"\n")
            with s.makefile("rb") as inp:
                for line in inp:
                    if line.startswith(b"#"):
                        if type(token) in (str,int):
                            print(json.dumps(dict(jsonrpc="2.0",method="notifications/progress",
                                params=dict(progressToken=token,progress=int(line[1:])))),flush=True)
                        continue
                    if json.loads(line).get("status"):
                        return {"content":[dict(type="text",text=line.decode().strip())],"isError":False}
        raise RuntimeError
    raise ValueError

if __name__=="__main__":
    import os
    if any(k.startswith(("ANTHROPIC","SSY_")) for k in os.environ):
        raise SystemExit(65)
    for raw in sys.stdin:
        msg=json.loads(raw)
        if "id" not in msg:continue
        try: answer=dict(result=reply(msg))
        except Exception:answer=dict(error={"code":-32603,"message":"tool unavailable"})
        print(json.dumps(dict(jsonrpc="2.0",id=msg["id"],**answer)),flush=True)
