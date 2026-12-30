"""`pass`, `<<=` / `>>=`, and the errors for `**` and chained comparisons (spec 101)."""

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

CHAIN = "comparisons cannot be chained; write `a < b and b < c`"
POWER = "there is no `**` operator; use `x * x`, or `pow(x, y)` for floats"


@pytest.mark.parametrize("expr, msg, col, length", [
    ("1 < x < 3", CHAIN, 15, 1),
    ("x == 1 != 2", CHAIN, 16, 2),
    ("x in xs in ys", CHAIN, 17, 2),
    ("x < 3 not in xs", CHAIN, 15, 3),
    ("x ** 2", POWER, 11, 2),
])
def test_syntax_errors(expr, msg, col, length):
    with pytest.raises(ParserError) as e:
        parse(tokenize(f"def f() -> void:\n    y = {expr}\n"))
    assert (e.value.message, e.value.col, e.value.length) == (msg, col, length)


@pytest.mark.parametrize("expr", ["(1 < 2) == true", "1 < 2 and 2 < 3", "not 1 < 2"])
def test_not_a_chain(expr):
    analyze(desugar_module(parse(tokenize(f"def main() -> int:\n    y = {expr}\n    return 0\n"))))


def test_pass_does_not_return():
    with pytest.raises(CompileError, match="does not return on all paths"):
        analyze(desugar_module(parse(tokenize("def main() -> int:\n    pass\n"))))


def test_shift_assignment_needs_a_variable():
    with pytest.raises(CompileError):
        analyze(desugar_module(parse(tokenize("def main() -> int:\n    x <<= 1\n    return 0\n"))))


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "small_syntax.rw"
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(tmp_path / "a"), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(tmp_path / "a")], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()
