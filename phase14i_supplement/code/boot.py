"""Isolated client bootstrap. There is no provider credential inside this sandbox."""
import os, sys
sys.path.insert(0,"/")
import direct

if __name__=="__main__":
    # Consume a local single-trial nonce only. Leave the original prompt on stdin.
    base=sys.argv[1]
    assert base.startswith("http://127.0.0.1:") and base.endswith("/api")
    nonce=os.read(0,48)
    while len(nonce)<48:
        chunk=os.read(0,48-len(nonce))
        if not chunk:raise SystemExit(64)
        nonce+=chunk
    os.environ.update(direct.configure(base,nonce.decode("ascii")))
    os.execv("/claude",sys.argv[2:])
