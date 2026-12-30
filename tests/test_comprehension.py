"""List comprehensions (spec 102)."""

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


def _parse(body: str):
    return parse(tokenize(f"def main() -> int:\n    {body}\n    return 0\n"))


@pytest.mark.parametrize("body, msg", [
    ("x = [a for a in [1] for b in [2]]", "a comprehension has one `for`; use a loop for more"),
    ("x = [a for a in [1] if a > 0 if a < 2]", "a comprehension has one `if`; join the conditions with `and`"),
    ("x = [a for a, b in range(3)]", "range() gives one value at a time; it cannot be unpacked"),
    ("x = {a: 1 for a in [1]}", "there are no dict comprehensions; fill the dict in a loop"),
    ("x = [a, a for a in [1]]", "expected ']' to close the list, got KW_FOR ('for')"),
])
def test_syntax_errors(body, msg):
    with pytest.raises(ParserError) as e:
        _parse(body)
    assert e.value.message == msg


@pytest.mark.parametrize("body, msg", [
    ("x = [a for a in 5]", "cannot iterate over `int`"),
    ("x = [a for a in [1] if a]", "comprehension condition must be bool, found `int`"),
    ("x = [print(a) for a in [1]]", "list elements cannot be void"),
    ("x = [a for a, b in [1]]", "cannot unpack `int` into 2 names"),
    ("x = [a for a in range(1.5)]", "range() takes int, found `float`"),
    ("print([a for a in [1]])\n    print(a)", "undefined variable: a"),
    ("x: List[string] = [a for a in [1]]\n    print(x)",
     "type mismatch: declared `List[string]`, value has type `List[int]`"),
])
def test_type_errors(body, msg):
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(_parse(body)))
    assert e.value.diagnostic.message == msg


def _run(src: Path, out: Path, opt: str) -> str:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    return run.stdout


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "comprehension.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_scopes_and_size(tmp_path, opt):
    """In a closure, inside another comprehension's parts, with cleanups, and
    with enough elements that copying the list on each append would time out."""
    src = tmp_path / "a.rw"
    src.write_text(
        "class Res:\n    n: int\n\n    def close(self) -> void:\n        print(\"close\")\n\n"
        "def num(s: string) -> Result[int, string]:\n"
        "    match str_to_int(s):\n        case Some(n):\n            return Ok(n)\n"
        "        case None:\n            return Err(\"bad \" + s)\n\n"
        "def all(xs: List[string]) -> Result[List[int], string]:\n"
        "    with Res(1) as r:\n        return Ok([num(x)? + r.n for x in xs])\n"
        "    return Ok([])\n\n"
        "def main() -> int:\n"
        "    x = \"s\"\n    k = 10\n"
        "    g: Callable[[int], List[int]] = lambda n: [x + k + n for x in range(n)]\n"
        "    print(g(3))\n    print(x)\n"
        "    print(all([\"1\", \"2\"]))\n    print(all([\"1\", \"z\", \"3\"]))\n"
        "    print([len([y for y in range(z) if y % 2 == 0]) for z in [w + 1 for w in range(4)]])\n"
        "    print([v * 2 for v in [1, 2]] == [2, 4])\n"
        "    big = [str(i) for i in [j for j in range(1000000)] if i % 2 == 1]\n"
        "    print(f\"{len(big)} {big[-1]}\")\n"
        "    return 0\n")
    assert _run(src, tmp_path / "a", opt).splitlines() == [
        "[13, 14, 15]", "s", "close", "Ok([2, 3])", "close", 'Err("bad z")',
        "[1, 1, 2, 2]", "true", "500000 999999"]
