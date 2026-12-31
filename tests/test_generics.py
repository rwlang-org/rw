"""Generic functions (spec 108)."""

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

LIB = '''LIMIT: int = 3
def helper(x: int) -> int:
    return x + LIMIT
def twice[T](x: T, f: Callable[[T], T]) -> T:
    return f(f(x))
def pair[A, B](a: A, b: B) -> tuple[A, B]:
    print(helper(1))
    return (a, b)
def orelse[T](o: Option[T], other: Option[T] = None) -> Option[T]:
    match o:
        case Some(v):
            return Some(v)
        case None:
            return other
'''

PROGRAM = '''import lib
from lib import pair as pr, orelse
class Item:
    x: int
def id[T](x: T) -> T:
    return x
def map[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    out: List[U] = []
    for x in xs:
        out = list_push(out, f(x))
    return out
def compose[A, B, C](f: Callable[[A], B], g: Callable[[B], C]) -> Callable[[A], C]:
    def h(x: A) -> C:
        y: B = f(x)
        return g(y)
    return h
def count[T](xs: List[T], i: int) -> int:
    if i == len(xs):
        return 0
    return 1 + count(xs, i + 1)
def even[T](x: T, n: int) -> bool:
    return true if n == 0 else odd(x, n - 1)
def odd[T](x: T, n: int) -> bool:
    return false if n == 0 else even(x, n - 1)
def swap[A, B](p: tuple[A, B]) -> tuple[B, A]:
    return (p[1], p[0])
def try_all[T, E](rs: List[Result[T, E]]) -> Result[List[T], E]:
    out: List[T] = []
    for r in rs:
        out = list_push(out, r?)
    return Ok(out)
def die[T](x: T) -> Never:
    panic("no")
def par[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    fs = [spawn f(x) for x in xs]
    return [await z for z in fs]
def dbl(x: int) -> int:
    return x * 2
def vals[V](d: Dict[string, V]) -> List[V]:
    return [d[k] for k in d]
def chan1[T](x: T) -> T:
    c: Channel[T] = chan_new(1)
    chan_send(c, x)
    for v in c:
        return v
    return x
def main() -> int:
    print(lib.twice(3, lambda x: x + 1))
    print(pr("a", 2.5))
    a: u8 = id(3)
    print(a)
    f: Callable[[string], string] = id
    print(f("fv"))
    print(map([1, 2], id))
    print(map(["1", "x"], str_len))
    print(map([1, 2], lambda x: map([x, x], lambda y: (x, str(y)))))
    g = compose(dbl, lambda n: "n" + str(n))
    print(g(4))
    print(count(["a", "b"], 0))
    print(even(1.5, 10))
    print(swap((1, "z")))
    r: Result[List[int], string] = try_all([Ok(1), Ok(2)])
    print(r)
    print(try_all([mk(1), mk(0)]))
    print(par([1, 2, 3], dbl))
    print(par([Item(1), Item(2)], lambda t: Item(t.x + 1)))
    print(orelse(Some(1)))
    n: Option[string] = orelse(None)
    print(n)
    print(orelse(None, other=Some(Item(9))))
    print(vals({"a": [1], "b": []}))
    print(chan1(Item(5)))
    print(await spawn id(7))
    big: List[u8] = map([1, 2], lambda x: u8(x))
    print(big)
    print(map(map([1], lambda x: Some(x)), lambda o: unwrap_or(o, 0)))
    b: Option[int] = id(None)
    print(b)
    k = id(adder())
    print(k(1))
    return 0
def adder() -> Callable[[int], int]:
    return lambda q: q + 100
def mk(x: int) -> Result[int, string]:
    return Err("zero") if x == 0 else Ok(x)
def str_len(s: string) -> int:
    return len(s)
'''

EXPECTED = '''5
4
("a", 2.5)
3
fv
[1, 2]
[1, 1]
[[(1, "1"), (1, "1")], [(2, "2"), (2, "2")]]
n8
2
true
("z", 1)
Ok([1, 2])
Err("zero")
[2, 4, 6]
[Item(x=2), Item(x=3)]
Some(1)
None
Some(Item(x=9))
[[1], []]
Item(x=5)
7
[1, 2]
[1]
None
101
'''

DEFS = '''def p[T](x: T, y: T) -> T:
    return x

def map[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    return [f(x) for x in xs]

'''
MAIN = "def main() -> int:\n    return 0\n"
OPAQUE = ("`T` stands for any type; a trait allows more, such as `[T: Show]` for print and str, "
          "`Eq` for ==, `Ord` for <, and `Hashable` for Dict keys")


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _errors(src: str) -> list[tuple[str, str | None]]:
    with pytest.raises(CompileError) as e:
        _analyze(src)
    return [(d.message, d.help) for d in e.value.diagnostics]


@pytest.mark.parametrize("opt", ["0", "2"])
def test_program(tmp_path, opt):
    (tmp_path / "lib.rw").write_text(LIB)
    src = tmp_path / "main.rw"
    src.write_text(PROGRAM)
    assert _run(src, tmp_path / "a", opt) == EXPECTED


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "generics.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


def _run(src: Path, out: Path, opt: str) -> str:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    return run.stdout


@pytest.mark.parametrize("src, msg", [
    ("def f[](x: int) -> int:\n    return 0\n", "expected type parameter name, got RBRACK (']')"),
    ("def f[T, T](x: T) -> T:\n    return x\n", "duplicate type parameter `T`"),
    ("class C:\n    def m[T](self, x: T) -> T:\n        return x\n",
     "a method cannot have type parameters; only a top-level function, a class, or an enum can"),
    ('extern "c" def f[T](x: T) -> T\n',
     "an extern function cannot have type parameters; only a top-level function, a class, or an enum can"),
    ("def main() -> int:\n    def g[T](x: T) -> T:\n        return x\n    return 0\n",
     "a nested function cannot have type parameters; only a top-level function, a class, or an enum can"),
])
def test_syntax_errors(src, msg):
    with pytest.raises(ParserError) as e:
        parse(tokenize(src))
    assert e.value.message == msg


@pytest.mark.parametrize("body, msg", [
    ("return str(x)", "str does not support `T`"),
    ("print([x])\n    return \"\"", "print does not support `List[T]`: it contains `T`"),
    ("return \"\" if x == x else \"a\"", "cannot compare `T` with `==`"),
    ("return x", "return type mismatch: expected `string`, found `T`"),
])
def test_body_is_checked_without_calls(body, msg):
    assert _errors(f"def f[T](x: T) -> string:\n    {body}\n{MAIN}") == [(msg, OPAQUE)]


@pytest.mark.parametrize("src, msg", [
    ("class C:\n    x: int\ndef f[C](x: C) -> C:\n    return x\n", "type parameter `C` has the name of a type"),
    ("def f[T, U](x: T) -> T:\n    return x\n", "type parameter `U` is not in the signature of `f`"),
    ("def f[T](d: Dict[T, int]) -> T:\n    return x\n",
     "Dict keys must be integers, bool, string, enums or tuples of them, found `T`"),
])
def test_declaration_errors(src, msg):
    assert [m for m, _ in _errors(src + MAIN)] == [msg]


@pytest.mark.parametrize("call, msg, hint", [
    ("p(1.5, \"a\")", "argument 2 of `p`: expected `float`, found `string`", "`T` is `float`, from argument 1"),
    ("map(3, lambda x: x)", "argument 1 of `map`: expected `List[T]`, found `int`", None),
    ("map([1], lambda x: print(x))", "type parameter `U` of `map` cannot be void", None),
    ("map([1], lambda x, y: x)", "lambda takes 2 parameter(s) but `Callable[[int], U]` has 1", None),
    ("map([1], p)", "`p` has type `Callable[[T, T], T]`, which does not fit `Callable[[int], U]`", None),
    ("map([], lambda x: x)", "cannot infer the type of `x` in this lambda: nothing says what `T` is",
     "declare the type of the other arguments, or pass a function instead of a lambda"),
    ("p(None, None)", "cannot infer type parameter `T` of `p`",
     "nothing in this call says what `T` is; declare the type of the argument, "
     "or of the variable that takes the result"),
    ("p(1)", "`p` expects 2 argument(s), got 1", None),
    ("f = p", "cannot infer type parameter `T` of `p` used as a value",
     "use it where a Callable type is expected: an argument, a variable declared with a Callable type, "
     "or a return value"),
    ("f: Callable[[int, int], string] = p",
     "`p` has type `Callable[[T, T], T]`, which does not fit `Callable[[int, int], string]`", None),
])
def test_call_errors(call, msg, hint):
    assert _errors(f"{DEFS}def main() -> int:\n    {call}\n    return 0\n") == [(msg, hint)]


@pytest.mark.parametrize("arg", ["[x]", "(x, x)"])
def test_endless_instances(arg):
    src = f"def f[T](x: T) -> int:\n    return f({arg})\ndef main() -> int:\n    return f(1)\n"
    [(msg, _)] = _errors(src)
    assert msg.startswith("`f` calls itself with ever larger types (in `f[")
    assert msg.endswith(", needed at <input>:2)") and len(msg) < 200


def test_instances():
    src = DEFS + (
        "def unused[T](x: T) -> T:\n    return x\n"
        "def main() -> int:\n    p(1, 2)\n    p(3, 4)\n    p(\"a\", \"b\")\n    return 0\n")
    assert _analyze(src).instances == [(None, "p[int]"), (None, "p[string]")]


def test_warnings_once():
    src = ("def f[T](x: T) -> T:\n    y = 1\n    return x\n"
           "def main() -> int:\n    f(1)\n    f(\"\")\n    return 0\n")
    assert [w.message for w in _analyze(src).warnings] == ["unused variable `y`"]
