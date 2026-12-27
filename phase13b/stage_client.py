"""Materialize the private, pinned client/bridge package. Only mock endpoints can launch."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

H = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def replace(s, x, y):
    assert s.count(x) == 1, x
    return s.replace(x, y)


def stage(original, claude, dest):
    assert __debug__
    rt = original / "evidence/p13/gcd-B-metered"
    grant = json.loads((rt / "owner-explore.json").read_bytes())
    assert sha(rt / "checked.json") == grant["offline_pin"]
    pins = json.loads((rt / "checked.json").read_bytes())["pins"]
    assert all(
        (original / name).resolve().is_relative_to(original) and sha(original / name) == digest
        for name, digest in pins.items()
    )
    assert sha(claude) == "74c5538dddbdbacc701f55ada9b49f5b28790929678fcefe7e2e0c0331e48eb2"
    assert (
        sha(original / ".tools/bwrap")
        == "bf6cf3d4456665f5d80c14eb79a76e0ce87b39a0883e614a161658b4ec33492c"
    )
    dest.mkdir(mode=0o700)
    target = dest / "phase1_4models"
    target.mkdir()
    pin = {}

    def cp(f, n):
        assert f.is_file() and not f.is_symlink()
        pin[n] = sha(f)
        shutil.copyfile(f, target / n)
        assert sha(target / n) == pin[n]

    for name in [
        "core.py",
        "adapters.py",
        "relay.py",
        "requirements.lock",
        "manage.py",
        "receipts.py",
        "mock_cli.py",
        "client_boot.py",
    ]:
        file = original / name
        assert sha(file) == sha(H.parent / "phase1_4models" / name)
        cp(file, name)
    for name in [
        "tool_watch.py",
        "live.py",
        "gcd_guard.py",
        "platform_check.py",
        "work_boundary.py",
        "work_checkpoint.py",
    ]:
        cp(rt / "overlay" / name, name)
    cp(rt / "gate_control.py", "gate_control.py")
    for name in ["work_seed.py", "fixture_gateway.py"]:
        cp(H / name, name)
    shutil.copytree(H.parent / "EDA_Phase1_4Models", dest / "EDA_Phase1_4Models")
    b = dest / "bin"
    b.mkdir()
    for path, name in [(original / ".tools/bwrap", "bwrap"), (claude, "claude")]:
        shutil.copyfile(path, b / name)
        (b / name).chmod(0o700)
        assert sha(b / name) == sha(path)
    # Preserve agent setup checks and the actual MCP session, tool handler and backup code.
    # Exclude the original B recovery prompt and all upstream service configuration.
    f = target / "live.py"
    s = f.read_text()
    start = s.index("prompt(self.slot)+")
    end = s.index("\n            execute,", start)
    s = s[:start] + 'b"Use eda run to copy input to output.\\n",' + s[end:]
    s = replace(s, "stderr=-3,", 'stderr=(out/"client.stderr").open("xb"),')
    s = replace(s, 'os.environ["SSY_AUTH_FILE"]', 'os.environ["LOCAL_DUMMY_FILE"]')
    f.write_text(s)
    f = target / "client_boot.py"
    s = replace(f.read_text(), "https://router.shengsuanyun.com/api", "http://127.0.0.1:14455/api")
    s = replace(
        s, 'ENABLE_TOOL_SEARCH="0",', 'ENABLE_TOOL_SEARCH="0", CLAUDE_CODE_MAX_RETRIES="0",'
    )
    f.write_text(s)
    f = target / "platform_check.py"
    s = f.read_text()
    start = s.index("def network_id(")
    end = s.index("\ndef ", start + 6)
    f.write_text(
        s[:start]
        + """def network_id(ns):
    if not ns or os.stat(ns).st_ino == os.stat("/proc/self/ns/net").st_ino:
        raise ValueError("fixture requires independent network namespace")
    only=run('nsenter','--net='+ns,'/usr/bin/python3','-I','-c',
        'import socket;assert [s for i,s in socket.if_nameindex()]==["lo"];print("loopback")')
    assert only==b"loopback"
    return sha(str(os.stat(ns).st_ino).encode()+only)

"""
        + s[end:]
    )
    assert "shengsuanyun.com" not in (target / "client_boot.py").read_text()
    (dest / "bundle.json").write_text(
        json.dumps(
            dict(
                source=pin,
                files={f.name: sha(f) for f in target.iterdir()},
                client=sha(b / "claude"),
                mock_only=True,
                upstream=None,
            ),
            indent=2,
        )
    )
    print("packed", len(pin), "client+bridge files; reviewed pins", len(pins))


if __name__ == "__main__":
    stage(*(Path(x).resolve() for x in sys.argv[1:]))
