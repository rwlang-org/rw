"""Variadic parameters (spec 116)."""

from __future__ import annotations

import pytest

from rwc.formatter import format_source
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse

from .test_generics import REPO, _analyze, _errors, _run

DEFS = '''def t(*xs: int) -> int:
    return len(xs)
def j(a: string, *b: string) -> int:
    return len(a) + len(b)
def g[T](*xs: T) -> int:
    return len(xs)
def d(a: int = 1, *b: int) -> int:
    return a + len(b)
class P:
    x: int
'''


def _main(*lines: str) -> str:
    return DEFS + "def main() -> int:\n" + "".join(f"    {line}\n" for line in lines) + "    return 0\n"


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "variadic.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


def test_calls(tmp_path):
    (tmp_path / "lib.rw").write_text("def count(*xs: u8) -> int:\n    return len(xs)\n")
    src = tmp_path / "main.rw"
    src.write_text("import lib\nfrom lib import count as n\n" + _main(
        "print([t(), t(1), t(1, 2), t(*[1, 2, 3]), t(*[])])",
        "print([d(), d(5), d(5, 6), d(5, *[1, 2]), d(a=7)])",
        "print([g(1, 2), g(\"a\"), g(*[1.5]), g(None, Some(1))])",
        "print([lib.count(1, 2), n(255)])",
        "f: Callable[[List[int]], int] = t",
        "print(f([1, 2]))",
    ))
    assert _run(src, tmp_path / "a", "2") == "[0, 1, 2, 3, 0]\n[1, 5, 6, 7, 7]\n[2, 1, 1, 2]\n[2, 1]\n2\n"


@pytest.mark.parametrize("line, msg", [
    ('t("a")', "an argument for `*xs` must be `int`, found `string`"),
    ('t(1, "a")', "an argument for `*xs` must be `int`, found `string`"),
    ("t([1])", "an argument for `*xs` must be `int`, found `List[int]`"),
    ('g(1, "a")', "an argument for `*xs` must be `int`, found `string`"),
    ("g()", "cannot infer type parameter `T` of `g`"),
    ("t(*3)", "argument 1 of `t`: expected `List[int]`, found `int`"),
    ("t(1, *[2])", "`*` must give all the arguments for `*xs` of `t`"),
    ("t(*[1], *[2])", "`*` must give all the arguments for `*xs` of `t`"),
    ('j(*["a"])', "`*` must give all the arguments for `*b` of `j`"),
    ("j()", "`j` missing argument `a`"),
    ('j("a", b=["x"])', "`*b` of `j` cannot be passed by name"),
    ("d(1, 2, a=3)", "`d` got multiple values for argument `a`"),
    ("print(*[1])", "`*` can only give the arguments for a `*` parameter"),
    ("P(*[1])", "`*` can only give the arguments for a `*` parameter"),
])
def test_call_errors(line, msg):
    assert [m for m, _ in _errors(_main(line))] == [msg]


@pytest.mark.parametrize("src, msg", [
    ("def f(*a: int, b: int) -> int:\n    return 0\n",
     "a parameter list, except at its end, cannot have a `*` parameter"),
    ("def f(*a: int = 1) -> int:\n    return 0\n",
     "`*a` cannot have a default; it is an empty list without arguments"),
    ('extern "c" def f(*a: int) -> int\n', "an extern function cannot have a `*` parameter"),
    ("trait A:\n    def f(self, *a: int) -> int\n", "a method of a trait cannot have a `*` parameter"),
    ("def f() -> int:\n    def g(*a: int) -> int:\n        return 1\n    return 0\n",
     "a nested function cannot have a `*` parameter"),
])
def test_definition_errors(src, msg):
    with pytest.raises(ParserError) as e:
        parse(tokenize(src))
    assert e.value.message == msg


def test_the_parameter_is_a_list():
    sig = _analyze(_main()).functions[(None, "j")]
    assert [str(t) for _, t in sig.params] == ["string", "List[string]"]


def test_format():
    src = "def f(a: int,* b:int) -> int:\n    return f(1,* b)*2\n"
    assert format_source(src) == "def f(a: int, *b: int) -> int:\n    return f(1, *b) * 2\n"
