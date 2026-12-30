"""`for` over a record with `next(self) -> Option[T]` (spec 99)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent


def _error(method: str, loop: str = "for x in It(1):") -> str:
    src = (f"class It:\n    n: int\n\n{method}\n"
           f"def main() -> int:\n    {loop}\n        print(1)\n    return 0\n")
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize(src))))
    return e.value.diagnostic.message


@pytest.mark.parametrize("method", [
    "",
    "    def next(self) -> int:\n        return 1\n",
    "    def next(self, by: int = 1) -> Option[int]:\n        return Some(by)\n",
    "    def next() -> Option[int]:\n        return None\n",
])
def test_not_an_iterator(method):
    assert _error(method) == "cannot iterate over `It`"


def test_unpacking_needs_a_tuple():
    method = "    def next(self) -> Option[int]:\n        return None\n"
    assert _error(method, "for a, b in It(1):") == "cannot unpack `int` into 2 names"


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], cwd=REPO, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "iterator.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_control_flow(tmp_path, opt):
    """The iterable is evaluated once, loops nest, and `return` in the body
    runs the cleanups around it."""
    src = tmp_path / "a.rw"
    src.write_text(
        "class Up:\n    n: int\n    end: int\n\n"
        "    def next(self) -> Option[int]:\n"
        "        if self.n >= self.end:\n            return None\n"
        "        self.n += 1\n        return Some(self.n)\n\n"
        "    def close(self) -> void:\n        print(f\"close {self.n}\")\n\n"
        "def make(end: int) -> Up:\n    print(\"make\")\n    return Up(0, end)\n\n"
        "def find(want: int) -> int:\n"
        "    with make(10) as u:\n"
        "        for x in u:\n"
        "            if x == want:\n                return x * 100\n"
        "    return 0\n\n"
        "def main() -> int:\n"
        "    for a in make(3):\n"
        "        if a == 2:\n            continue\n"
        "        for b in Up(0, 9):\n"
        "            if b > a:\n                break\n"
        "            print(f\"{a} {b}\")\n"
        "    print(find(4))\n    print(find(11))\n"
        "    f = spawn find(2)\n    print(await f)\n"
        "    return 0\n")
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout.splitlines() == [
        "make", "1 1", "3 1", "3 2", "3 3", "make", "close 4", "400", "make", "close 10", "0",
        "make", "close 2", "200"]


def test_lines_of_a_reader(tmp_path):
    (tmp_path / "in.txt").write_text("one\r\n\ntwo\nlast")
    src = tmp_path / "a.rw"
    src.write_text(
        "import bufio\n\ndef main() -> int:\n"
        f'    fd = open("{tmp_path}/in.txt", "r")\n'
        "    r = bufio.reader(fd)\n"
        "    print(r.read_line())\n"
        "    for line in r:\n        print(f\"[{line}]\")\n"
        "    print(r.err)\n    close(fd)\n    return 0\n")
    run = _run(src, tmp_path / "a", "2")
    assert (run.returncode, run.stdout.splitlines()) == (0, ['Some("one")', "[]", "[two]", "[last]", "0"]), run.stderr
