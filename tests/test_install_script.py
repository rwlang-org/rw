"""install.sh, with a local directory in place of the GitHub release (#84)."""

import hashlib
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "install.sh"

PLATFORMS = {
    ("Darwin", "arm64"): "macos-arm64",
    ("Linux", "x86_64"): "linux-x86_64",
    ("Linux", "aarch64"): "linux-arm64",
}


@pytest.fixture
def env(tmp_path):
    """An environment whose `uname` is ours and whose release has v9.8.7."""
    bin_ = tmp_path / "fake"
    bin_.mkdir()
    (bin_ / "uname").write_text('#!/bin/sh\n[ "$1" = -s ] && echo "$FAKE_OS" || echo "$FAKE_ARCH"\n')
    (bin_ / "sysctl").write_text("#!/bin/sh\necho 0\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    release = tmp_path / "release" / "v9.8.7"
    release.mkdir(parents=True)
    for platform in PLATFORMS.values():
        name = f"rw-9.8.7-{platform}"
        d = tmp_path / "build" / name
        d.mkdir(parents=True)
        (d / "rwc").write_text(f"#!/bin/sh\necho rwc 9.8.7 {platform}\n")
        (d / "rwc").chmod(0o755)
        with tarfile.open(release / f"{name}.tar.gz", "w:gz") as t:
            t.add(d, name)
        digest = hashlib.sha256((release / f"{name}.tar.gz").read_bytes()).hexdigest()
        (release / f"{name}.tar.gz.sha256").write_text(f"{digest}  {name}.tar.gz\n")
    return os.environ | {
        "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"), "RW_VERSION": "v9.8.7",
        "RW_BASE_URL": f"file://{tmp_path / 'release'}", "FAKE_OS": "Linux", "FAKE_ARCH": "x86_64",
    }


def install(env, **more):
    env = {k: v for k, v in env.items() if k not in ("RW_INSTALL_DIR", "RW_BIN_DIR")} | more
    return subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)


@pytest.mark.parametrize("machine", PLATFORMS)
def test_install_for_each_platform(env, tmp_path, machine):
    r = install(env, FAKE_OS=machine[0], FAKE_ARCH=machine[1])
    assert r.returncode == 0, r.stderr
    link = tmp_path / "home/.local/bin/rwc"
    assert subprocess.run([link], capture_output=True, text=True).stdout == f"rwc 9.8.7 {PLATFORMS[machine]}\n"
    assert f'export PATH="{link.parent}:$PATH"' in r.stdout
    assert [p.name for p in (tmp_path / "home/.local/share/rw").iterdir()] == ["9.8.7"]


def test_install_again_and_to_other_directories(env, tmp_path):
    for _ in range(2):
        r = install(env, RW_INSTALL_DIR=str(tmp_path / "a b"), RW_BIN_DIR=str(tmp_path / "c d"))
        assert r.returncode == 0, r.stderr
    assert (tmp_path / "c d/rwc").resolve() == (tmp_path / "a b/9.8.7/rwc").resolve()


def test_wrong_checksum_installs_nothing(env, tmp_path):
    for f in (tmp_path / "release/v9.8.7").glob("*.tar.gz"):
        f.write_bytes(f.read_bytes() + b"x")
    r = install(env)
    assert r.returncode == 1 and "checksum mismatch" in r.stderr
    assert not (tmp_path / "home/.local/bin/rwc").exists()
    assert list((tmp_path / "home/.local/share/rw").iterdir()) == []


def test_refusals(env, tmp_path):
    assert "no release build for Linux riscv64" in install(env, FAKE_ARCH="riscv64").stderr
    assert "no release build for Darwin x86_64" in install(env, FAKE_OS="Darwin").stderr
    assert "is not a version" in install(env, RW_VERSION="../../x").stderr
    assert "cannot download" in install(env, RW_VERSION="1.0.0").stderr
    mine = tmp_path / "home/.local/bin/rwc"
    mine.write_text("mine")
    assert "is not a link" in install(env).stderr
    assert mine.read_text() == "mine"
