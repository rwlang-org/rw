"""The non-exhaustive-match warning (spec 75)."""

from __future__ import annotations

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import parse
from rwc.sema import analyze


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _match_warnings(params: str, target: str, arms: str) -> list:
    src = f"def f({params}) -> int:\n    match {target}:\n{arms}    return 0\ndef main() -> int:\n    return 0\n"
    return [w.message for w in _analyze(src).warnings if w.code == "non-exhaustive-match"]


def test_int_without_catch_all():
    arms = '        case 1:\n            print("x")\n        case 2 | 3:\n            print("x")\n'
    assert _match_warnings("n: int", "n", arms) == ["match does not cover every `int` value"]


def test_string_without_catch_all():
    arms = '        case "a":\n            print("x")\n'
    assert _match_warnings("s: string", "s", arms) == ["match does not cover every `string` value"]


@pytest.mark.parametrize("last", ["case _:", "case other:"])
def test_catch_all_and_binding_are_exhaustive(last):
    arms = f'        case 1:\n            print("x")\n        {last}\n            print("x")\n'
    assert _match_warnings("n: int", "n", arms) == []


def test_bool_needs_both_values():
    only_true = '        case true:\n            print("x")\n'
    assert _match_warnings("b: bool", "b", only_true) == ["match does not cover every value: `false` is not matched"]
    both = only_true + '        case false:\n            print("x")\n'
    assert _match_warnings("b: bool", "b", both) == []


def test_tuple_reports_a_missing_value():
    arms = '        case (true, _):\n            print("x")\n        case (false, true):\n            print("x")\n'
    assert _match_warnings("a: bool, b: bool", "(a, b)", arms) == [
        "match does not cover every value: `(false, false)` is not matched"
    ]


def test_tuple_of_bools_covered_without_catch_all():
    arms = (
        '        case (true, _) | (false, true):\n            print("x")\n'
        '        case (false, false):\n            print("x")\n'
    )
    assert _match_warnings("a: bool, b: bool", "(a, b)", arms) == []


def test_tuple_with_int_element():
    arms = '        case (_, 0):\n            print("x")\n        case (true, n):\n            print("x")\n'
    assert _match_warnings("a: bool, m: int", "(a, m)", arms) == [
        "match does not cover every value: `(false, _)` is not matched"
    ]


def test_tuple_of_ints_without_catch_all():
    arms = '        case (1, 2):\n            print("x")\n'
    assert _match_warnings("a: int, b: int", "(a, b)", arms) == ["match does not cover every `tuple[int, int]` value"]


def test_nested_tuple():
    arms = (
        '        case ((true, _), _):\n            print("x")\n'
        '        case ((false, true), _):\n            print("x")\n'
        '        case ((false, false), x):\n            print("x")\n'
    )
    assert _match_warnings("a: bool, b: bool, n: int", "((a, b), n)", arms) == []


def test_covered_bool_tuple_counts_as_returning():
    # Every path returns through the match, so no "missing return" error.
    src = (
        "def f(a: bool, b: bool) -> int:\n"
        "    match (a, b):\n"
        "        case (true, _):\n            return 1\n"
        "        case (false, _):\n            return 2\n"
        "def main() -> int:\n    return f(true, false)\n"
    )
    assert _analyze(src).warnings == []


def test_uncovered_match_still_needs_a_return():
    src = (
        "def f(n: int) -> int:\n"
        "    match n:\n"
        "        case 1:\n            return 1\n"
        "def main() -> int:\n    return f(1)\n"
    )
    with pytest.raises(CompileError):
        _analyze(src)
