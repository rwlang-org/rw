"""`in` and `not in` (spec 89)."""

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
    ("    print(1 in 2)\n", "`in` needs a List, a Dict, a string or Bytes on the right, found `int`"),
    ("    print(\"a\" in [1])\n", None),
    ("    xs = [1]\n    print(\"a\" not in xs)\n",
     "`not in` on `List[int]` needs `int` on the left, found `string`"),
    ("    d = {\"a\": 1}\n    print(1 in d)\n",
     "`in` on `Dict[string, int]` needs `string` on the left, found `int`"),
    ("    print(1 in \"1\")\n", "`in` on `string` needs `string` on the left, found `int`"),
    ("    m = mutex_new()\n    print(m in [m])\n", "`in` cannot compare `Mutex`"),
    ("    m = mutex_new()\n    print((1, m) in [(1, m)])\n",
     "`in` cannot compare `tuple[int, Mutex]`: it contains `Mutex`"),
    ("    print(1 in [1] in [true])\n", None),
    ("    print(1 not [1])\n", None),
    ("    for x in 1 in [1]:\n        print(1)\n", None),
])
def test_errors(body, msg):
    with pytest.raises((CompileError, ParserError)) as e:
        analyze(desugar_module(parse(tokenize("def main() -> int:\n" + body + "    return 0\n"))))
    if msg is not None:
        assert e.value.diagnostic.message == msg


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "in_operator.rw"
    out = tmp_path / "a"
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()
