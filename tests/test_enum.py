"""Enums (spec 77)."""

from __future__ import annotations

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

COLOR = "enum Color:\n    Red\n    Green\n    Blue\n\n"


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _main(body: str) -> str:
    return COLOR + "def main() -> int:\n" + body + "    return 0\n"


def _error(src: str) -> str:
    with pytest.raises(CompileError) as e:
        _analyze(src)
    return e.value.diagnostic.message


def _match_warnings(arms: str) -> list:
    src = COLOR + f"def f(c: Color) -> int:\n    match c:\n{arms}    return 0\ndef main() -> int:\n    return 0\n"
    return [w.message for w in _analyze(src).warnings if w.code == "non-exhaustive-match"]


def test_variants_compare_and_flow_through_types():
    src = COLOR + (
        "class Pixel:\n    color: Color\n\n"
        "def pick(b: bool) -> Color:\n    return Color.Red if b else Color.Blue\n\n"
        "def main() -> int:\n"
        "    p = Pixel(pick(true))\n"
        "    xs: List[Color] = [p.color, Color.Green]\n"
        "    print(xs[0] == Color.Red and xs[1] != Color.Red)\n"
        "    return 0\n"
    )
    _analyze(src)


def test_match_on_every_variant_is_exhaustive_and_returns():
    src = COLOR + (
        "def code(c: Color) -> int:\n    match c:\n"
        "        case Color.Red:\n            return 1\n"
        "        case Color.Green | Color.Blue:\n            return 2\n"
        "def main() -> int:\n    return 0\n"
    )
    assert _analyze(src).warnings == []


def test_missing_variant_is_reported():
    arms = '        case Color.Red | Color.Blue:\n            print("x")\n'
    assert _match_warnings(arms) == ["match does not cover every value: `Color.Green` is not matched"]


def test_enum_in_tuple_pattern():
    src = COLOR + (
        "def f(c: Color, b: bool) -> int:\n    match (c, b):\n"
        "        case (Color.Red, _):\n            print(1)\n"
        "        case (_, true):\n            print(2)\n"
        "    return 0\n"
        "def main() -> int:\n    return 0\n"
    )
    assert [w.message for w in _analyze(src).warnings] == [
        "match does not cover every value: `(Color.Green, false)` is not matched"
    ]


@pytest.mark.parametrize(("body", "message"), [
    ("    x = Color.Purple\n", "enum Color has no variant `Purple`"),
    ("    x = Color()\n", "enum `Color` cannot be called; use one of its variants, like `Color.Red`"),
    ("    x = Color.Red + Color.Red\n", "operator `+` requires int or float, found `Color`"),
    ("    x = Color.Red < Color.Blue\n",
     "`<` requires int or float on both sides, or two strings, found `Color` and `Color`"),
    ("    x = Color.Red == 0\n", "`==` requires same type, found `Color` and `int`"),
    ("    print(Color.Red)\n", "print does not support `Color`"),
    ("    match Color.Red:\n        case Color.Red:\n            print(1)\n"
     "        case Color.Red:\n            print(2)\n", "duplicate pattern Color.Red"),
    ("    match 1:\n        case Color.Red:\n            print(1)\n",
     "pattern of type `Color` cannot match a `int`"),
])
def test_errors(body, message):
    assert _error(_main(body)) == message


def test_name_clashes():
    assert _error(COLOR + "class Color:\n    x: int\n") == "duplicate type: Color"
    assert _error(COLOR + "def Color() -> int:\n    return 0\n") == "`Color` is already an enum"


def test_duplicate_variant_is_a_parse_error():
    with pytest.raises(ParserError, match="duplicate variant `A` in enum E"):
        parse(tokenize("enum E:\n    A\n    A\n"))
