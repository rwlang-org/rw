"""select over channel receives (spec 78)."""

from __future__ import annotations

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

HEAD = "def main() -> int:\n    a: Channel[int] = chan_new(0)\n    b: Channel[string] = chan_new(0)\n"


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _main(body: str) -> str:
    return HEAD + body + "    return 0\n"


def _error(src: str) -> str:
    with pytest.raises(CompileError) as e:
        _analyze(src)
    return e.value.diagnostic.message


def test_bindings_are_options_of_the_element_type():
    src = _main(
        "    select:\n"
        "        case chan_recv(a) as x:\n"
        "            y: Option[int] = x\n"
        "            assert_eq(1, 1)\n"
        "        case chan_recv(b) as s:\n"
        "            t: Option[string] = s\n"
        "            assert_eq(1, 1)\n"
        "        case _:\n"
        "            print(\"idle\")\n"
    )
    _analyze(src)


def test_returns_when_every_arm_returns():
    src = (
        "def first(a: Channel[int], b: Channel[int]) -> int:\n"
        "    select:\n"
        "        case chan_recv(a):\n            return 1\n"
        "        case chan_recv(b):\n            return 2\n"
        "def main() -> int:\n    return 0\n"
    )
    _analyze(src)
    with pytest.raises(CompileError, match="does not return on all paths"):
        _analyze(src.replace("            return 2\n", "            print(2)\n"))


def test_select_is_still_a_plain_name():
    src = "def main() -> int:\n    select: int = 1\n    select = select + 1\n    print(select)\n    return 0\n"
    _analyze(src)


@pytest.mark.parametrize(("body", "message"), [
    ("    select:\n        case chan_recv(1) as x:\n            print(1)\n",
     "chan_recv in a select needs a Channel, found `int`"),
    ("    x = 1\n    select:\n        case chan_recv(a) as x:\n            print(1)\n",
     "variable `x` already declared"),
])
def test_errors(body, message):
    assert _error(_main(body)) == message


@pytest.mark.parametrize(("body", "message"), [
    ("    select:\n        case _:\n            print(1)\n",
     "a select needs at least one `chan_recv` case"),
    ("    select:\n        case _:\n            print(1)\n        case chan_recv(a):\n            print(2)\n",
     "`case _:` must be the last arm of a select"),
    ("    select:\n        case chan_send(a, 1):\n            print(1)\n",
     "a select case must be `chan_recv(ch) as name` or `_`"),
])
def test_parse_errors(body, message):
    with pytest.raises(ParserError, match=message.replace("(", r"\(").replace(")", r"\)")):
        parse(tokenize(_main(body)))
