"""Property tests of the front end (Hypothesis).

The examples are the same on every run. To search further, for example after
changing the lexer or the parser (the weekly `fuzz` workflow does this):

    RW_FUZZ_EXAMPLES=20000 uv run pytest tests/test_property.py
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from rwc import ast_nodes as A
from rwc.diagnostics import TOO_DEEP, CompileError
from rwc.formatter import format_source
from rwc.irgen import generate
from rwc.lexer import LexerError, tokenize
from rwc.loader import load_program
from rwc.parser import ParserError, parse
from rwc.sema import analyze_program

REPO = Path(__file__).resolve().parent.parent
FUZZ = int(os.environ.get("RW_FUZZ_EXAMPLES", "0"))


def examples(n: int) -> settings:
    return settings(max_examples=FUZZ or n, derandomize=not FUZZ, database=None, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])


# ---------- any input gives a result or a diagnostic ----------

PIECE = re.compile(r'\n *|\w+|"[^"\n]*"|[^\w\s]| +')
PROGRAMS = [PIECE.findall(p.read_text()) for p in sorted((REPO / "examples").glob("*.rw"))
            if p.stat().st_size < 3000]
PIECES = sorted({piece for program in PROGRAMS for piece in program})


def front_end(source: str) -> None:
    """Lexer to type checker; only the documented errors may come out."""
    try:
        parse(tokenize(source))
    except (LexerError, ParserError) as e:
        assert e.line >= 1 and e.col >= 1 and e.message
        return
    formatted = format_source(source)
    assert format_source(formatted) == formatted
    path = str(REPO / "examples" / "fuzz.rw")
    try:
        analyze_program(load_program(source, path), path)
    except CompileError as e:
        assert e.diagnostics


@given(st.text(max_size=200))
@examples(200)
def test_any_text(source):
    front_end(source)


@given(st.lists(st.sampled_from(PIECES), max_size=60))
@examples(200)
def test_any_pieces(pieces):
    front_end("def main() -> int:\n    " + " ".join(pieces))


@st.composite
def damaged_program(draw):
    pieces = list(draw(st.sampled_from(PROGRAMS)))
    for _ in range(draw(st.integers(1, 3))):
        i = draw(st.integers(0, len(pieces) - 1))
        n = draw(st.integers(0, 3))
        pieces[i:i + n] = draw(st.lists(st.sampled_from(PIECES), max_size=2))
        assume(pieces)
    return "".join(pieces)


@given(damaged_program())
@examples(300)
def test_damaged_programs(source):
    front_end(source)


# ---------- operators group as in Python ----------

BINARY = ["+", "-", "*", "/", "%", "<<", ">>", "&", "|", "^", "==", "!=", "<", "<=", ">", ">=", "and", "or"]


def _compound(inner):
    operand = inner | inner.map(lambda e: f"({e})")
    return (st.tuples(operand, st.sampled_from(BINARY), operand).map(" ".join)
            | st.tuples(st.sampled_from(["-", "~", "not "]), operand).map("".join)
            | st.tuples(operand, st.just("if"), operand, st.just("else"), operand).map(" ".join))


EXPRESSIONS = st.recursive(st.sampled_from(["a", "b", "1", "2"]), _compound, max_leaves=12)
PY_OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%", ast.LShift: "<<", ast.RShift: ">>",
          ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
          ast.Gt: ">", ast.GtE: ">=", ast.And: "and", ast.Or: "or", ast.USub: "-", ast.Invert: "~", ast.Not: "not"}


def python_tree(e):
    match e:
        case ast.Name():
            return e.id
        case ast.Constant():
            return e.value
        case ast.UnaryOp():
            return PY_OPS[type(e.op)], python_tree(e.operand)
        case ast.BinOp():
            return PY_OPS[type(e.op)], python_tree(e.left), python_tree(e.right)
        case ast.BoolOp():  # `a or b or c` is one node; rw nests to the left
            tree = python_tree(e.values[0])
            for v in e.values[1:]:
                tree = PY_OPS[type(e.op)], tree, python_tree(v)
            return tree
        case ast.Compare():
            assume(len(e.ops) == 1)  # rw has no chained comparisons
            return PY_OPS[type(e.ops[0])], python_tree(e.left), python_tree(e.comparators[0])
        case ast.IfExp():
            return "if", python_tree(e.body), python_tree(e.test), python_tree(e.orelse)
    raise AssertionError(e)


def rw_tree(e):
    match e:
        case A.Name():
            return e.name
        case A.IntLit():
            return e.value
        case A.UnaryOp():
            return e.op, rw_tree(e.operand)
        case A.BinOp():
            return e.op, rw_tree(e.left), rw_tree(e.right)
        case A.IfExpr():
            return "if", rw_tree(e.then), rw_tree(e.cond), rw_tree(e.els)
    raise AssertionError(e)


@given(EXPRESSIONS)
@examples(300)
def test_precedence_is_pythons(text):
    try:
        expected = python_tree(ast.parse(text, mode="eval").body)
    except SyntaxError:  # such as `1 + not a`
        assume(False)
    fn = parse(tokenize(f"def f() -> int:\n    return {text}\n")).functions[0]
    assert rw_tree(fn.body[0].value) == expected


# ---------- deep nesting ----------

NESTED = {
    "parentheses": lambda n: "(" * n + "1" + ")" * n,
    "lists": lambda n: "[" * n + "1" + "]" * n,
    "unary": lambda n: "-" * n + "1",
    "sum": lambda n: "+".join(["1"] * n),
    "ternary": lambda n: "1 if true else " * n + "1",
}


@pytest.mark.parametrize("kind", NESTED)
def test_nesting(kind):
    def compile_nested(n: int) -> None:
        program = load_program(f"def main() -> int:\n    x = {NESTED[kind](n)}\n    return 0\n", "deep.rw")
        generate(program, analyze_program(program, "deep.rw"))

    compile_nested(300)
    with pytest.raises(CompileError, match=TOO_DEEP):
        compile_nested(10_000)
