#!/bin/bash
set -eu
cd "$(dirname "$0")"
d=$PWD/tools/engine
mkdir -p "$d/bin" "$d/plugins" "$d/gpg"
curl -fsSLo "$d/key.asc" https://download.docker.com/linux/ubuntu/gpg
export GNUPGHOME="$d/gpg"
gpg --batch --dearmor -o - "$d/key.asc" >"$d/docker.gpg"
gpg --batch --show-keys --with-colons "$d/docker.gpg" |grep -q '9DC858229FC7DD38854AE2D88D81803C0EBFCD88'
curl -fsSL --retry 3 https://download.docker.com/linux/ubuntu/dists/jammy/InRelease > "$d/InRelease"
gpgv --keyring "$d/docker.gpg" "$d/InRelease"
curl -fsSL --retry 3 https://download.docker.com/linux/ubuntu/dists/jammy/stable/binary-amd64/Packages.gz > "$d/Packages.gz"
cd "$d"
awk 'length($1)==64 && $3=="stable/binary-amd64/Packages.gz"{print $1"  Packages.gz"}' InRelease|sha256sum -c -
gzip -dc Packages.gz >Packages
python3 - <<'PY'
import pathlib,subprocess,hashlib,concurrent.futures
pinned={
 'docker-ce':'5:28.5.2','docker-ce-cli':'5:28.5.2','containerd.io':'2.4.3',
 'docker-compose-plugin':'5.8.1','docker-buildx-plugin':'0.39.1'}
def download(name):
 candidates=[]
 for block in pathlib.Path('Packages').read_text().split('\n\n'):
    p=dict(l.split(': ',1) for l in block.splitlines() if not l.startswith(' ') and ': ' in l)
    if p.get('Package')==name and p['Version']==pinned[name]+'-1~ubuntu.22.04~jammy':candidates.append(p)
 p,=candidates
 print(name,p['Version'],p['Filename'],p['SHA256'],flush=True)
 f=pathlib.Path(name+'.deb')
 if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest()!=p['SHA256']:
    subprocess.run(['curl','-fsSL','--retry','3','https://download.docker.com/linux/ubuntu/'+p['Filename'],'-o',str(f)],check=True)
 assert hashlib.sha256(f.read_bytes()).hexdigest()==p['SHA256']
with concurrent.futures.ThreadPoolExecutor(5) as pool:list(pool.map(download,['docker-ce','docker-ce-cli','containerd.io','docker-compose-plugin','docker-buildx-plugin']))
PY
for f in *.deb; do dpkg-deb -x "$f" root;done
cp root/usr/bin/{docker,dockerd,containerd,ctr,containerd-shim-runc-v2,runc,docker-proxy} bin/
cp root/usr/libexec/docker/cli-plugins/docker-{compose,buildx} plugins/
for f in bin/*; do echo "$f"; ldd "$f" || :; done
