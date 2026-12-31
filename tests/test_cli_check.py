"""`rwc check`: parse and type-check without generating code (spec 48)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _check(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "rwc.cli", "check", *args],
                          capture_output=True, text=True, cwd=REPO)


def test_ok_file(tmp_path):
    rw = tmp_path / "ok.rw"
    rw.write_text("def main() -> int:\n    print(\"hi\")\n    return 0\n")
    r = _check(str(rw))
    assert r.returncode == 0, r.stderr
    assert f"{rw}: ok" in r.stdout
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ok.rw"]


def test_quiet(tmp_path):
    rw = tmp_path / "ok.rw"
    rw.write_text("def main() -> int:\n    return 0\n")
    r = _check("-q", str(rw))
    assert r.returncode == 0
    assert r.stdout == ""


def test_type_error_reported():
    r = _check("tests/bad/type_mismatch.rw")
    assert r.returncode == 1
    assert "error" in r.stderr
    assert "type_mismatch.rw" in r.stderr


def test_parse_error_reported(tmp_path):
    rw = tmp_path / "bad.rw"
    rw.write_text("def main() -> int:\n    return (\n")
    r = _check(str(rw))
    assert r.returncode == 1
    assert "bad.rw:" in r.stderr


def test_multiple_files_keep_going(tmp_path):
    ok = tmp_path / "ok.rw"
    ok.write_text("def main() -> int:\n    return 0\n")
    r = _check("tests/bad/undefined_variable.rw", str(ok))
    assert r.returncode == 1
    assert "undefined_variable.rw" in r.stderr
    assert f"{ok}: ok" in r.stdout


def test_examples_check():
    r = _check("-q", "examples/web_app.rw")
    assert r.returncode == 0, r.stderr


def test_library_without_main(tmp_path):
    rw = tmp_path / "lib.rw"
    rw.write_text("# a library\n\ndef twice(n: int) -> int:\n    return n * 2\n")
    r = _check(str(rw))
    assert (r.returncode, r.stdout) == (0, f"{rw}: ok\n"), r.stderr
    build = subprocess.run([sys.executable, "-m", "rwc.cli", "build", str(rw)], capture_output=True, text=True, cwd=REPO)
    assert build.returncode == 1
    assert "every rw program must define" in build.stderr and "lib.rw:1:1" in build.stderr


def test_library_body_and_a_wrong_main_are_checked(tmp_path):
    rw = tmp_path / "lib.rw"
    rw.write_text("def f() -> int:\n    return nope\n")
    assert "undefined variable: nope" in _check(str(rw)).stderr
    rw.write_text("def main(n: int) -> int:\n    return n\n")
    assert "main must take no parameters" in _check(str(rw)).stderr


def test_directory(tmp_path):
    (tmp_path / "sub").mkdir()
    for name in ("a.rw", "sub/b.rw"):
        (tmp_path / name).write_text("def f() -> int:\n    return 1\n")
    (tmp_path / "c.txt").write_text("not rw")
    r = _check(str(tmp_path), str(tmp_path / "a.rw"))
    assert r.returncode == 0
    assert r.stdout == f"{tmp_path}/a.rw: ok\n{tmp_path}/sub/b.rw: ok\n"


def test_whole_stdlib():
    r = _check("-q", "stdlib")
    assert r.returncode == 0, r.stderr
