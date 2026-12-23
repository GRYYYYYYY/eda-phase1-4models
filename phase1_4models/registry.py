import json, urllib.request as u, hashlib


def get(url, headers={}):
    return u.urlopen(u.Request(url, headers=headers), timeout=60).read()


t = json.loads(
    get(
        "https://auth.docker.io/token?service=registry.docker.io&scope=repository:openroad/orfs:pull"
    )
)["token"]
digest = "sha256:05eec13a76cd648c255b369b7886cdf9b6a71e0afda8f48d4dab3b5e8b104045"
h = {
    "Authorization": "Bearer " + t,
    "Accept": "application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json,application/vnd.oci.image.index.v1+json",
}
base = "https://registry-1.docker.io/v2/openroad/orfs/"
if __name__ == "__main__":
    b = get(base + "manifests/" + digest, h)
    assert hashlib.sha256(b).hexdigest() == digest[7:]
    open("evidence/orfs.json", "wb").write(b)
    x = json.loads(b)
    print(
        x.keys(),
        sum(a["size"] for a in x.get("layers", [])),
        x.get("manifests", [])[:1],
    )
    d = next(
        m["digest"]
        for m in x["manifests"]
        if m["platform"] == {"architecture": "amd64", "os": "linux"}
    )
    b = get(base + "manifests/" + d, h)
    assert hashlib.sha256(b).hexdigest() == d[7:]
    open("evidence/amd64.json", "wb").write(b)
