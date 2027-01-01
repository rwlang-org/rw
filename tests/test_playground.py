"""The playground (spec 128): its server with a stand-in for docker, and, if
PLAYGROUND_TEST_IMAGE names an image with rwc, programs in real containers."""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from rwc.driver import compile_source

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "playground"
IMAGE = os.environ.get("PLAYGROUND_TEST_IMAGE", "")

# Answers by what the program says instead of compiling it.
DOCKER = """#!/bin/sh
echo "$*" >> "$CALLS"
code=$(cat)
case "$code" in
  broken) echo compile; echo "error: no" >&2; exit 1;;
  slow) sleep 1; echo run; echo done;;
  killed) echo run; exit 137;;
  missing) echo "docker: no such image" >&2; exit 125;;
  *) echo run; printf '%s' "$code"; echo warning >&2; exit 3;;
esac
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("playground") / "playground"
    compile_source((SITE / "main.rw").read_text(), str(SITE / "main.rw"), out)
    return out


@contextlib.contextmanager
def _server(exe: Path, data: Path, **env: str):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([exe], stdout=subprocess.DEVNULL, env={
        **os.environ, "PLAYGROUND_PORT": str(port), "PLAYGROUND_DATA": str(data), "PLAYGROUND_SITE": str(SITE), **env})
    try:
        for _ in range(200):
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port)):
                break
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
        assert proc.poll() is None
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(20)


def _call(url: str, body: object = None, content_type: str = "application/json"):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"Content-Type": content_type} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


@pytest.fixture
def fake(exe, tmp_path):
    (tmp_path / "bin").mkdir()
    docker = tmp_path / "bin" / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    path = f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return lambda **env: _server(exe, tmp_path / "data", PATH=path, CALLS=str(tmp_path / "calls"), **env)


def test_run(fake, tmp_path):
    with fake(PLAYGROUND_IMAGE="img") as url:
        code = 'say "é" \\ \n'
        assert _call(url + "/api/run", {"code": code}) == (
            200, {"stage": "run", "status": 3, "timeout": False, "stdout": code.rstrip("\n"), "stderr": "warning\n"})
        assert _call(url + "/api/run", {"code": "broken"}) == (
            200, {"stage": "compile", "status": 1, "timeout": False, "stdout": "", "stderr": "error: no\n"})
        assert _call(url + "/api/run", {"code": "killed"})[1]["timeout"] is True
        assert _call(url + "/api/run", {"code": "missing"}) == (500, {"error": "the program could not be started"})
    first = (tmp_path / "calls").read_text()
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--memory=", "--pids-limit=", "--user=65534",
                 " img "):
        assert flag in first


def test_bad_requests(fake):
    with fake() as url:
        for path in ("/api/run", "/api/programs"):
            assert _call(url + path, {"code": "x" * 65537})[0] == 400
            assert _call(url + path, {"code": 1}) == (400, {"error": "code is missing"})
            assert _call(url + path, [1])[0] == 400
            assert _call(url + path, b"{")[0] == 400
            # What a form on another site can send.
            assert _call(url + path, {"code": "x"}, "text/plain")[0] == 400


def test_jobs(fake):
    with fake(PLAYGROUND_JOBS="2") as url, concurrent.futures.ThreadPoolExecutor(4) as pool:
        started = time.monotonic()
        results = list(pool.map(lambda _: _call(url + "/api/run", {"code": "slow"}), range(4)))
        assert all(r[1]["stdout"] == "done\n" for r in results)
        assert time.monotonic() - started >= 2


def test_share(fake, tmp_path):
    with fake(PLAYGROUND_MAX_PROGRAMS="2") as url:
        code = "def main() -> int:\n    return 0\n"
        status, answer = _call(url + "/api/programs", {"code": code})
        assert status == 201 and re.fullmatch(r"\w{12}", answer["id"])
        assert _call(f"{url}/api/programs/{answer['id']}") == (200, {"code": code})
        for other in ("a" * 12, "..%2Fcalls", "x", answer["id"] + ".rw"):
            assert _call(f"{url}/api/programs/{other}")[0] == 404
        assert _call(url + "/api/programs", {"code": code})[1]["id"] != answer["id"]
        assert _call(url + "/api/programs", {"code": code})[0] == 507
    with fake(PLAYGROUND_MAX_PROGRAMS="2") as url:   # they are kept
        assert _call(f"{url}/api/programs/{answer['id']}") == (200, {"code": code})
        assert _call(url + "/api/programs", {"code": code})[0] == 507


def test_pages(fake):
    with fake() as url:
        for path in ("/", "/p/abcdefghijkm", "/static/app.js", "/static/style.css"):
            with urllib.request.urlopen(url + path) as r:
                assert r.status == 200 and "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_examples_compile(tmp_path):
    source = (SITE / "static" / "app.js").read_text()
    examples = re.findall(r'^  "([\w ]+)": `(.*?)`,$', source, re.S | re.M)
    assert len(examples) >= 4
    for i, (_, code) in enumerate(examples):
        assert "\\" not in code and "${" not in code
        compile_source(code, str(tmp_path / f"e{i}.rw"), tmp_path / f"e{i}")
        assert subprocess.run([tmp_path / f"e{i}"], capture_output=True, timeout=20).returncode == 0


# ---- with docker ----

real = pytest.mark.skipif(not IMAGE or shutil.which("docker") is None, reason="PLAYGROUND_TEST_IMAGE is not set")


@pytest.fixture(scope="module")
def run(exe, tmp_path_factory):
    with _server(exe, tmp_path_factory.mktemp("data"), PLAYGROUND_IMAGE=IMAGE) as url:
        def run(*lines: str) -> dict:
            code = "import process\ndef main() -> int:\n" + "".join(f"    {line}\n" for line in lines)
            status, answer = _call(url + "/api/run", {"code": code})
            assert status == 200, answer
            return answer
        yield run


@real
def test_container(run):
    r = run('print("hi")', "return 7")
    assert r == {"stage": "run", "status": 7, "timeout": False, "stdout": "hi\n", "stderr": ""}
    r = run("return x")
    assert r["stage"] == "compile" and "undefined" in r["stderr"] and r["stdout"] == ""
    r = run("xs = [1]", "return xs[len(os_args()) + 5]")
    assert r["status"] == 134 and r["stderr"] == "rw: list_at: index out of bounds\n"


@real
def test_container_limits(run):
    started = time.monotonic()
    r = run("while true:", "    pass", "return 0")
    assert r["timeout"] and time.monotonic() - started < 30
    r = run('s = "xxxxxxxxxxxxxxxxxxxx"', "for _ in range(100000):", "    print(s)", "return 0")
    assert len(r["stdout"]) == 65536 and r["status"] == 0
    # Ends also if something keeps the output open.
    started = time.monotonic()
    run('proc_start(["sh", "-c", "setsid sleep 1000 >/proc/1/fd/1 &"])', 'print(len(proc_start(["sleep", "1000"])))',
        "return 0")
    assert time.monotonic() - started < 50


@real
def test_container_isolation(run):
    r = run('print(dial("tcp://1.1.1.1:53") < 0)',
            'for c in ["id -u", "touch /opt/rw/x || echo no", "ls /var/run/docker.sock || echo no", '
            '"grep CapEff /proc/self/status"]:',
            '    print(unwrap(process.run(["sh", "-c", c])).stdout[:-1])', "return 0")
    assert r["stdout"].split("\n")[:4] == ["true", "65534", "no", "no"]
    assert r["stdout"].split()[-1].strip("0") == ""
    left = subprocess.run(["docker", "ps", "-q", "--filter", f"ancestor={IMAGE}"], capture_output=True, text=True)
    assert left.stdout == ""
