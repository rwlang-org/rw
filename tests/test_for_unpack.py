"""Unpacking in `for`, enumerate, zip and dict_items (spec 91)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("body, msg", [
    ("    for a, b in [1, 2]:\n        print(a)\n", "cannot unpack `int` into 2 names"),
    ("    for a, b, c in [(1, 2)]:\n        print(a)\n", "cannot unpack `tuple[int, int]` into 3 names"),
    ("    for a, a in [(1, 2)]:\n        print(a)\n", "`a` appears more than once in unpacking"),
    ("    b = \"\"\n    for a, b in [(1, 2)]:\n        print(a)\n    print(b)\n",
     "loop variable `b` is already declared as `string`, not `int`"),
    ("    for a, b in range(3):\n        print(a)\n", "range() gives one value at a time; it cannot be unpacked"),
    ("    for a, b in {\"k\": 1}:\n        print(a)\n", "cannot unpack `string` into 2 names"),
    ("    print(enumerate(1))\n", "enumerate argument 1 must be a List, a string or Bytes, found `int`"),
    ("    print(zip([1]))\n", "zip takes at least 2 arguments, got 1"),
    ("    print(zip([1], {1: 2}))\n", "zip argument 2 must be a List, a string or Bytes, found `Dict[int, int]`"),
    ("    print(dict_items([1]))\n", "dict_items argument must be a Dict, found `List[int]`"),
    ("    f = spawn zip([1], [2])\n", "cannot spawn the builtin `zip`"),
])
def test_errors(body, msg):
    with pytest.raises((CompileError, ParserError)) as e:
        analyze(desugar_module(parse(tokenize("def main() -> int:\n" + body + "    return 0\n"))))
    assert (e.value.diagnostic.message if isinstance(e.value, CompileError) else e.value.message) == msg


def _run(src: Path, out: Path, opt: str = "2") -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "for_unpack.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


def test_a_function_of_the_program_wins(tmp_path):
    (tmp_path / "lib.rw").write_text("def enumerate(n: int) -> int:\n    return n + 1\n")
    src = tmp_path / "main.rw"
    src.write_text(
        "from lib import enumerate\n\n"
        "def zip(a: string) -> string:\n    return a + \"!\"\n\n"
        "def main() -> int:\n"
        "    print(zip(\"mine\"))\n    print(enumerate(1))\n    print(await spawn zip(\"s\"))\n"
        "    print(dict_items({1: 2}))\n    return 0\n")
    run = _run(src, tmp_path / "a")
    assert (run.returncode, run.stdout) == (0, "mine!\n2\ns!\n[(1, 2)]\n")
