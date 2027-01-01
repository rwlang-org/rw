"""tls:// for dial and listen (spec 127), against Python's ssl module."""

from __future__ import annotations

import contextlib
import os
import select
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rwc.driver import compile_source

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs the openssl command")

# Each prints one line for its test. Everything is done on the main thread if
# the first argument is `main`, and in a fiber if it is `fiber`.
CLIENT = '''
def failed(what: string) -> string:
    e = last_error()
    return what + " " + error_name(e) + ": " + error_message(e)

def send(c: int, b: Bytes) -> int:
    return write_all(c, b)

def talk(addr: string, size: int) -> string:
    c = dial(addr)
    if c < 0:
        return failed("dial")
    if not str_starts_with(peer_addr(c), "tls://127.0.0.1:"):
        return peer_addr(c)
    part = bytes_from_str(str_join(["0123456789abcdef" for _ in range(size / 16)], ""))
    f = spawn send(c, part)
    got = 0
    while got < size:
        b = read(c, 100000)
        if len(b) == 0:
            return failed("read")
        got += len(b)
    await f
    shutdown(c, "write")
    rest = read(c, 10)
    e = last_error()
    close(c)
    return f"echo {got} {len(rest)} {e}"

def main() -> int:
    args = os_args()
    size = unwrap(str_to_int(args[3]))
    if args[1] == "main":
        print(talk(args[2], size))
    else:
        print(await spawn talk(args[2], size))
    return 0
'''
SERVER = '''
# print() is buffered when the output is a pipe.
def say(s: string) -> void:
    write_all(1, bytes_from_str(s + "\\n"))

def serve(c: int) -> void:
    while true:
        b = read(c, 20000)
        if len(b) == 0:
            break
        write_all(c, b)
    say("end " + error_name(last_error()))
    close(c)

def main() -> int:
    args = os_args()
    ln = listen(args[1])
    if ln < 0:
        say("listen " + error_name(last_error()))
        return 1
    say(local_addr(ln))
    for _ in range(unwrap(str_to_int(args[2]))):
        c = accept(ln)
        spawn serve(c)
    sleep(300)
    return 0
'''


@pytest.fixture(scope="module")
def build(tmp_path_factory):
    td = tmp_path_factory.mktemp("programs")

    def build(name: str, source: str) -> str:
        exe = td / name
        if not exe.exists():
            compile_source(source, str(td / f"{name}.rw"), exe)
        return str(exe)
    return build


@pytest.fixture(scope="module")
def certs(tmp_path_factory) -> Path:
    """A CA, and certificates of it: `good` for localhost and 127.0.0.1,
    `other` for another name, `old` that has expired, and `self` of its own."""
    td = tmp_path_factory.mktemp("certs")

    def openssl(*args: str) -> None:
        subprocess.run(["openssl", *args], check=True, capture_output=True, cwd=td)
    new = ["req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    openssl(*new, "-x509", "-days", "30", "-subj", "/CN=test ca", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", "ca.key", "-out", "ca.pem")
    openssl(*new, "-x509", "-days", "30", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
            "-keyout", "self.key", "-out", "self.pem")
    for name, san, days in (("good", "DNS:localhost,IP:127.0.0.1", "30"), ("other", "DNS:example.com", "30"),
                            ("old", "DNS:localhost,IP:127.0.0.1", "-1")):
        openssl(*new, "-subj", f"/CN={name}", "-keyout", f"{name}.key", "-out", f"{name}.csr")
        (td / f"{name}.ext").write_text(f"subjectAltName={san}\n")
        validity = (["-days", days] if days != "-1" else
                    ["-not_before", "20200101000000Z", "-not_after", "20200201000000Z"])
        try:
            openssl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
                    "-extfile", f"{name}.ext", *validity, "-out", f"{name}.pem")
        except subprocess.CalledProcessError:
            assert name == "old"   # needs OpenSSL 3.4
    openssl("rsa", "-aes128", "-passout", "pass:secret", "-in", _rsa(td), "-out", "locked.key")
    return td


def _rsa(td: Path) -> str:
    subprocess.run(["openssl", "genrsa", "-out", "plain.key", "2048"], check=True, capture_output=True, cwd=td)
    return "plain.key"


@contextlib.contextmanager
def _python_server(certs: Path, name: str = "good", serve=None, minimum=None, maximum=None):
    """Echoes until the client says it is done. Gives the port and a list of
    the server names that clients asked for."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certs / f"{name}.pem", certs / f"{name}.key")
    if maximum is not None:
        ctx.minimum_version = minimum or ssl.TLSVersion.MINIMUM_SUPPORTED
        ctx.maximum_version = maximum
    names: list = []
    ctx.sni_callback = lambda sock, server_name, context: names.append(server_name)

    def echo(s: ssl.SSLSocket) -> None:
        while data := s.recv(65536):
            s.sendall(data)
        s.unwrap()

    def run() -> None:
        while True:
            try:
                conn, _ = ln.accept()
            except OSError:
                return
            with contextlib.suppress(OSError, ssl.SSLError):
                conn.settimeout(20)
                with ctx.wrap_socket(conn, server_side=True) as s:
                    (serve or echo)(s)
    with socket.create_server(("127.0.0.1", 0)) as ln:
        threading.Thread(target=run, daemon=True).start()
        yield ln.getsockname()[1], names


def _run(*args: object, **env: str) -> str:
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=60, env={**os.environ, **env})
    assert r.returncode in (0, 1), r.stderr
    return r.stdout.strip() + r.stderr.strip()


@pytest.fixture
def client(build):
    exe = build("client", CLIENT)
    return lambda where, addr, size=1600, **env: _run(exe, where, addr, size, **env)


@contextlib.contextmanager
def _rw_server(build, certs, name="good", connections=1, **env):
    addr = f"tls://127.0.0.1:0?cert={certs}/{name}.pem&key={certs}/{name}.key"
    proc = subprocess.Popen(
        [build("server", SERVER), addr, str(connections)],
        stdout=subprocess.PIPE, text=True, env={**os.environ, **env})
    try:
        addr = proc.stdout.readline().strip()
        assert addr.startswith("tls://127.0.0.1:"), addr
        yield int(addr.rsplit(":", 1)[1]), proc
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()


def _connect(certs: Path, port: int) -> ssl.SSLSocket:
    ctx = ssl.create_default_context(cafile=str(certs / "ca.pem"))
    return ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=20), server_hostname="localhost")


def _exchange(s: ssl.SSLSocket, data: bytes) -> bytes:
    """Send data and receive as much, both at once. On one thread: an SSLSocket
    must not be used by two."""
    s.setblocking(False)
    got = b""
    sent = 0
    deadline = time.monotonic() + 20
    while len(got) < len(data):
        assert time.monotonic() < deadline, f"sent {sent}, received {len(got)}"
        with contextlib.suppress(ssl.SSLWantReadError, ssl.SSLWantWriteError):
            if sent < len(data):
                sent += s.send(data[sent:sent + 16384])
        try:
            part = s.recv(100_000)
        except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
            select.select([s], [s] if sent < len(data) else [], [], 1)
            continue
        assert part, f"the server ended after {len(got)} bytes"
        got += part
    return got


@pytest.mark.parametrize("where", ["main", "fiber"])
@pytest.mark.parametrize("version", ["TLSv1_2", "TLSv1_3"])
def test_client(client, certs, where, version):
    with _python_server(certs, maximum=ssl.TLSVersion[version]) as (port, names):
        assert client(where, f"tls://localhost:{port}?ca={certs}/ca.pem") == "echo 1600 0 0"
        assert names == ["localhost"]
        # A number is not sent as a server name, and is compared as an address.
        assert client(where, f"tls://127.0.0.1:{port}?ca={certs}/ca.pem") == "echo 1600 0 0"
        assert names == ["localhost", None]


def test_reading_while_writing(client, certs):
    """More than the buffers hold, so that both directions have to wait."""
    with _python_server(certs) as (port, _):
        assert client("fiber", f"tls://localhost:{port}?ca={certs}/ca.pem", 16_000_000) == "echo 16000000 0 0"


@pytest.mark.parametrize("name, message", [
    ("other", "ECERT: hostname mismatch"), ("self", "ECERT: self-signed certificate"),
    ("old", "ECERT: certificate has expired")])
def test_client_rejects(client, certs, name, message):
    if not (certs / f"{name}.pem").exists():
        pytest.skip("this openssl cannot make an expired certificate")
    with _python_server(certs, name) as (port, _):
        assert client("fiber", f"tls://localhost:{port}?ca={certs}/ca.pem") == f"dial {message}"


def test_address_mismatch(client, certs):
    with _python_server(certs, "other") as (port, _):
        assert client("fiber", f"tls://127.0.0.1:{port}?ca={certs}/ca.pem") == "dial ECERT: IP address mismatch"


def test_the_certificates_of_the_system(client, certs):
    with _python_server(certs) as (port, _):
        addr = f"tls://localhost:{port}"
        assert client("main", addr).startswith("dial ECERT: unable to get")
        assert client("main", addr, SSL_CERT_FILE=str(certs / "ca.pem")) == "echo 1600 0 0"


def test_old_versions_are_refused(client, certs):
    with _python_server(certs, minimum=ssl.TLSVersion.TLSv1, maximum=ssl.TLSVersion.TLSv1_1) as (port, _):
        assert client("main", f"tls://localhost:{port}?ca={certs}/ca.pem").startswith(("dial ETLS:", "dial ECONNRESET"))


def test_not_a_tls_server(client, certs):
    with socket.create_server(("127.0.0.1", 0)) as ln:
        def serve() -> None:
            conn, _ = ln.accept()
            conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            conn.recv(10000)
            conn.close()
        threading.Thread(target=serve, daemon=True).start()
        assert client("fiber", f"tls://localhost:{ln.getsockname()[1]}").startswith("dial ETLS: ")


def test_an_end_that_was_not_announced(client, certs):
    def cut(s: ssl.SSLSocket) -> None:
        s.recv(100)
        s.sendall(b"half")
        socket.socket.shutdown(s, socket.SHUT_WR)
        time.sleep(0.5)
    with _python_server(certs, serve=cut) as (port, _):
        assert client("fiber", f"tls://localhost:{port}?ca={certs}/ca.pem").startswith("read ECONNRESET")


def test_without_openssl(client, tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as ln:
        out = client("fiber", f"tls://localhost:{ln.getsockname()[1]}", RW_OPENSSL_DIR=str(tmp_path))
    assert out.startswith("dial ENOTLS: OpenSSL 3 (libssl")


@pytest.mark.parametrize("workers", ["1", "4"])
def test_server(build, certs, workers):
    with _rw_server(build, certs, connections=9, RW_WORKERS=workers) as (port, proc):
        # Does not shake hands, and does not keep the others from it.
        idle = socket.create_connection(("127.0.0.1", port))
        errors: list = []

        def talk(n: int) -> None:
            try:
                with _connect(certs, port) as s:
                    data = bytes([n]) * 100_000
                    assert _exchange(s, data) == data
                    s.settimeout(20)
                    s.unwrap()
            except Exception as e:   # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=talk, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert errors == []
        idle.close()
        assert sorted(proc.stdout.read().split("\n")) == ["", *["end "] * 8, "end ECONNRESET"]


def test_client_that_does_not_trust_the_server(build, certs):
    with _rw_server(build, certs, "self") as (port, proc):
        with pytest.raises(ssl.SSLCertVerificationError):
            _connect(certs, port)
        assert proc.stdout.readline().startswith("end E")


def test_rw_to_rw(build, client, certs):
    with _rw_server(build, certs, RW_WORKERS="2") as (port, _):
        assert client("fiber", f"tls://localhost:{port}?ca={certs}/ca.pem", 3_200_000) == "echo 3200000 0 0"


@pytest.mark.parametrize("options, error", [
    ("", "EINVAL"), ("?cert={c}/good.pem", "EINVAL"), ("?cert={c}/good.pem&key={c}/good.key&ca={c}/ca.pem", "EINVAL"),
    ("?cert={c}/none.pem&key={c}/good.key", "ENOENT"), ("?cert={c}/good.pem&key={c}/other.key", "EINVAL"),
    ("?cert={c}/good.key&key={c}/good.key", "EINVAL"), ("?cert={c}/good.pem&key={c}/locked.key", "EINVAL"),
    ("?cert={c}/good.pem&key={c}/good.key&x=1", "EINVAL"), ("?cert=%zz&key={c}/good.key", "EINVAL"),
])
def test_bad_listen_addresses(build, certs, options, error):
    assert _run(build("server", SERVER), "tls://127.0.0.1:0" + options.format(c=certs), 0) == f"listen {error}"


def test_escapes_in_options(build, client, certs, tmp_path):
    odd = tmp_path / "a&b=%c d"
    odd.mkdir()
    shutil.copy(certs / "ca.pem", odd)
    with _rw_server(build, certs) as (port, _):
        path = str(odd / "ca.pem").replace("%", "%25").replace("&", "%26")
        assert client("main", f"tls://localhost:{port}?ca={path}") == "echo 1600 0 0"


@pytest.mark.parametrize("options, error", [
    ("?ca={c}/none.pem", "ENOENT"), ("?ca={c}/good.key", "EINVAL"), ("?ca=", "EINVAL"),
    ("?cert={c}/good.pem", "EINVAL"), ("?insecure=1", "EINVAL"),
])
def test_bad_dial_addresses(client, certs, options, error):
    with _python_server(certs) as (port, _):
        assert client("main", f"tls://localhost:{port}" + options.format(c=certs)).startswith(f"dial {error}:")


TIMEOUTS = '''
def main() -> int:
    args = os_args()
    t = mono_ns()
    print(dial_timeout("tls://localhost:" + args[1], 200))
    print(error_name(last_error()))
    print((mono_ns() - t) / 1000000 < 2000)
    c = dial("tls://localhost:" + args[2] + "?ca=" + args[3])
    set_read_timeout(c, 100)
    print(closing(c))
    f = spawn some(c)
    sleep(50)
    write(c, bytes_from_str("x"))
    print(len(await f))
    set_read_timeout(c, 0)
    g = spawn closing(c)
    sleep(50)
    close(c)
    print(await g)
    return 0

def some(c: int) -> Bytes:
    return read(c, 10)

def closing(c: int) -> string:
    b = read(c, 10)
    return f"{len(b)} {error_name(last_error())}"
'''


def test_timeouts_and_close(build, certs):
    """A server that accepts and says nothing, and one that echoes."""
    with socket.create_server(("127.0.0.1", 0)) as silent, _python_server(certs) as (port, _):
        out = _run(build("timeouts", TIMEOUTS), silent.getsockname()[1], port, certs / "ca.pem")
    assert out.split("\n") == ["-1", "ETIMEDOUT", "true", "0 ETIMEDOUT", "1", "0 EBADF"]


def test_programs_do_not_link_openssl(build):
    tool = ["otool", "-L"] if sys.platform == "darwin" else ["readelf", "-d"]
    if shutil.which(tool[0]) is None:
        pytest.skip(f"needs {tool[0]}")
    assert "ssl" not in _run(*tool, build("client", CLIENT)).split("\n", 1)[1]
