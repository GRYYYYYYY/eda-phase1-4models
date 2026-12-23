"""Read-only mirror for the one locked ORFS index and its amd64 content."""

import hashlib
import http.server
import json
import pathlib
import shutil
import urllib.parse

base = pathlib.Path("/inputs")
items = {}
for filename in ["orfs.json", "amd64.json"]:
    p = base / filename
    data = p.read_bytes()
    info = json.loads(data)
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    items["/v2/openroad/orfs/manifests/" + digest] = (p, info["mediaType"], digest)
for entry in [info["config"]] + info["layers"]:
    digest = entry["digest"]
    items["/v2/openroad/orfs/blobs/" + digest] = (
        base / "blobs" / digest[7:],
        "application/octet-stream",
        digest,
    )


class Mirror(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/v2/":
            source, kind, token = None, "application/json", None
        elif path in items:
            source, kind, token = items[path]
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Length", str(source.stat().st_size if source else 2))
        self.send_header("Content-Type", kind)
        self.send_header("Docker-Distribution-Api-Version", "registry/2.0")
        if token:
            self.send_header("Docker-Content-Digest", token)
        self.end_headers()
        if self.command == "GET":
            if source:
                with source.open("rb") as f:
                    shutil.copyfileobj(f, self.wfile, 1024 * 1024)
            else:
                self.wfile.write(b"{}")

    do_GET = do_HEAD


http.server.ThreadingHTTPServer(("127.0.0.1", 5000), Mirror).serve_forever()
