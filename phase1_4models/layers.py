from registry import base, h
import json, hashlib
from pathlib import Path
import concurrent.futures, requests, time

p = Path(".tools/orfs")
p.mkdir(exist_ok=True)


def pull(r):
    d = r["digest"]
    dst = p / d[7:]
    if (
        dst.exists()
        and hashlib.file_digest(dst.open("rb"), "sha256").hexdigest() == dst.name
    ):
        return
    for i in range(3):
        try:
            with requests.get(
                base + "blobs/" + d, headers=h, stream=True, timeout=100
            ) as resp:
                if resp.status_code != 200:
                    print(d[:16], resp.status_code, flush=True)
                    continue
                hash = hashlib.sha256()
                with dst.open("wb") as out:
                    for b in resp.iter_content(2**20):
                        hash.update(b)
                        out.write(b)
                assert hash.hexdigest() == dst.name
                print(d[:16], dst.stat().st_size, flush=True)
                return
        except Exception as e:
            print(d[:16], type(e).__name__, flush=True)
        time.sleep(2)
    raise RuntimeError(d)


x = json.load(open("evidence/amd64.json"))
with concurrent.futures.ThreadPoolExecutor(6) as ex:
    list(ex.map(pull, [x["config"]] + x["layers"]))
