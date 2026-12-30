"""Enum variants with payloads and nested patterns (spec 87)."""

from __future__ import annotations

import os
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
SHAPE = "enum Shape:\n    Circle(float)\n    Rect(int, int)\n    Empty\n\n"
TREE = "enum Tree:\n    Leaf\n    Node(Tree, int, Tree)\n\n"


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _error(body: str, prelude: str = SHAPE) -> str:
    with pytest.raises((CompileError, ParserError)) as e:
        _analyze(prelude + "def main() -> int:\n" + body + "    return 0\n")
    return e.value.diagnostic.message if isinstance(e.value, CompileError) else e.value.message


def _warnings(ty: str, arms: list[str], prelude: str = SHAPE) -> list:
    body = "".join(f'        case {a}:\n            print("x")\n' for a in arms)
    src = prelude + f"def f(v: {ty}) -> int:\n    match v:\n{body}    return 0\ndef main() -> int:\n    return 0\n"
    return [w.message for w in _analyze(src).warnings if w.code == "non-exhaustive-match"]


def _missing(ty: str, arms: list[str], prelude: str = SHAPE) -> str | None:
    found = _warnings(ty, arms, prelude)
    if not found:
        return None
    return found[0].split("`")[1]


@pytest.mark.parametrize("body, msg", [
    ("    s = Shape.Circle(1)\n", "argument 1 of `Shape.Circle`: expected `float`, found `int`"),
    ("    s = Shape.Rect(1)\n", "`Shape.Rect` takes 2 argument(s), got 1"),
    ("    s = Shape.Circle\n", "variant `Shape.Circle` carries 1 value(s)"),
    ("    s = Shape.Empty()\n", "variant `Shape.Empty` carries no value"),
    ("    s = Shape.Circel(1.0)\n", "enum Shape has no variant `Circel`"),
    ("    s = Shape.Rect(w=1, h=2)\n", "does not take keyword arguments"),
    ("    print(Shape.Empty == Shape.Empty)\n", "cannot compare `Shape` with `==`"),
    ("    spawn Shape.Circle(1.0)\n", "cannot spawn a constructor"),
])
def test_construction_errors(body, msg):
    assert msg in _error(body)


@pytest.mark.parametrize("target, pattern, msg", [
    ("Shape.Empty", "Shape.Rect(a)", "`Shape.Rect` carries 2 value(s), but the pattern has 1"),
    ("Shape.Empty", "Shape.Empty(a)", "`Shape.Empty` carries 0 value(s), but the pattern has 1"),
    ("Shape.Empty", "Shape.Circle", "variant `Shape.Circle` carries 1 value(s)"),
    ("Shape.Empty", "Shape.Nope(a)", "enum Shape has no variant `Nope`"),
    ("Shape.Empty", "Shape.Rect(a, a)", "variable `a` already declared"),
    ("Shape.Empty", "Shape.Rect(a, 1) | Shape.Circle(_)", "patterns joined by `|` cannot bind names"),
    ("Shape.Empty", 'Shape.Rect("a", _)', "pattern of type `string` cannot match a `int`"),
    ("Shape.Empty", "Some(1)", "pattern `Some(...)` cannot match a `Shape`"),
    ("Some(1)", "Shape.Circle(_)", "pattern of type `Shape` cannot match a `Option[int]`"),
    ("Some(1)", "Ok(1)", "pattern `Ok(...)` cannot match a `Option[int]`"),
    ("Some(1)", "Some(1, 2)", "`Some(...)` takes one pattern, got 2"),
    ("Some(1)", "Some((a, b))", "a tuple pattern cannot match a `int`"),
    ("(1, Some(2))", "(1, None, 3)", "tuple pattern has 3 elements"),
])
def test_pattern_errors(target, pattern, msg):
    assert msg in _error(f"    match {target}:\n        case {pattern}:\n            print(1)\n")


def test_void_payload():
    assert "variant `A` cannot carry void" in _error("", "enum E:\n    A(void)\n\n")


@pytest.mark.parametrize("ty, arms, missing", [
    ("Shape", ["Shape.Circle(_)", "Shape.Rect(_, _)", "Shape.Empty"], None),
    ("Shape", ["Shape.Circle(r)", "Shape.Empty"], "Shape.Rect(_, _)"),
    ("Shape", ["Shape.Circle(_) | Shape.Rect(0, _)", "Shape.Empty"], "Shape.Rect(_, _)"),
    ("Shape", ["Shape.Circle(_)", "other"], None),
    ("Option[bool]", ["Some(true)", "None"], "Some(false)"),
    ("Option[bool]", ["Some(true)", "Some(false)", "None"], None),
    ("Option[int]", ["Some(1)", "Some(n)"], "None"),
    ("Option[int]", ["Some(n)", "_"], None),
    ("Result[Option[bool], Shape]", ["Ok(Some(_))", "Err(_)"], "Ok(None)"),
    ("Result[int, Shape]", ["Ok(_)", "Err(Shape.Empty)", "Err(Shape.Circle(_))"], "Err(Shape.Rect(_, _))"),
    ("tuple[Option[int], bool]", ["(None, _)", "(Some(_), true)"], "(Some(_), false)"),
])
def test_exhaustiveness(ty, arms, missing):
    assert _missing(ty, arms) == missing


def test_exhaustiveness_of_a_recursive_enum_terminates():
    assert _missing("Tree", ["Tree.Leaf", "Tree.Node(Tree.Leaf, _, _)"], TREE) == (
        "Tree.Node(Tree.Node(_, _, _), _, _)"
    )
    assert _missing("Tree", ["Tree.Leaf", "Tree.Node(_, _, _)"], TREE) is None


def test_exhaustive_nested_match_counts_as_returning():
    _analyze(
        "def f(o: Option[bool]) -> int:\n    match o:\n"
        "        case Some(true):\n            return 1\n"
        "        case Some(false) | None:\n            return 2\n"
        "def main() -> int:\n    return f(None)\n"
    )


def test_plain_option_match_still_needs_both_arms():
    msg = _error("    match Some(1):\n        case Some(x):\n            print(x)\n")
    assert msg == "match on an Option must cover both Some and None"


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "RW_WORKERS": "4"})


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "enum_payload.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


# A tree reachable only through payload boxes must survive collections, and
# an enum of another module works through every way of naming it.
GC_LIB = """
enum Tree:
    Leaf
    Node(Tree, string, Tree)

def build(depth: int, tag: string) -> Tree:
    if depth == 0:
        return Tree.Leaf
    return Tree.Node(build(depth - 1, tag + "l"), tag, build(depth - 1, tag + "r"))
"""
GC_MAIN = """
import lib
from lib import Tree, build

def check(t: lib.Tree, tag: string) -> int:
    match t:
        case lib.Tree.Node(l, s, r):
            assert s == tag
            return check(l, tag + "l") + check(r, tag + "r") + 1
        case Tree.Leaf:
            return 0

def main() -> int:
    keep = build(12, "k")
    total = 0
    for i in range(30):
        total += check(build(8, "t"), "t")
        gc_collect()
    print(total)
    print(check(lib.Tree.Node(keep, "", Tree.Leaf), "") if false else check(keep, "k"))
    return 0
"""


@pytest.mark.parametrize("opt", ["0", "2"])
def test_payloads_survive_collections(tmp_path, opt):
    (tmp_path / "lib.rw").write_text(GC_LIB)
    src = tmp_path / "a.rw"
    src.write_text(GC_MAIN)
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stdout, run.stderr) == (0, "7650\n4095\n", "")
