"""Traits (spec 109)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.formatter import format_source
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent

LIB = '''trait Area:
    def area(self) -> int
    def bigger(self, other: Self) -> bool:
        return self.area() > other.area()
    def pair(self) -> tuple[Self, Self]:
        return (self, self)
class Box:
    n: int
impl Area for Box:
    def area(self) -> int:
        return self.n
impl Area for int:
    def area(self) -> int:
        return self
def best[T: Area](a: T, b: T) -> T:
    return a if a.bigger(b) else b
'''

PROGRAM = '''import lib
from lib import Area as A2, best
enum Dir:
    Up
    Down(int)
impl A2 for Dir:
    def area(self) -> int:
        match self:
            case Dir.Up:
                return 1
            case Dir.Down(n):
                return n
class Sq:
    w: int
    def twice(self) -> int:
        return self.area() * 2
impl lib.Area for Sq:
    def area(self) -> int:
        return self.w * self.w
trait Named:
    def tag(self, n: int) -> string
impl Named for Sq:
    def tag(self, n: int) -> string:
        return "sq" + str(n)
impl Named for List[int]:
    def tag(self, n: int) -> string:
        return f"list{len(self) + n}"
impl Named for bool:
    def tag(self, n: int) -> string:
        return "b" if self else "nb"
def both[T: A2 + Named](x: T) -> string:
    f: Callable[[int], string] = lambda k: x.tag(k)
    print(f(0))
    return go(x, lambda y: y.tag(3)) + str(x.area())
def go[T: Named, U](x: T, f: Callable[[T], U]) -> U:
    return f(x)
def same[T: Eq](xs: List[T], y: T) -> bool:
    return y in xs and xs[0] == y and (y, 1) == (y, 1)
def lt[T: Ord](a: T, b: T) -> bool:
    return a < b or a == b
def sort[T: Ord](xs: List[T]) -> List[T]:
    if len(xs) < 2:
        return xs
    p = xs[0]
    rest = xs[1:]
    out = list_push(sort([x for x in rest if x < p]), p)
    for x in sort([x for x in rest if not x < p]):
        out = list_push(out, x)
    return out
def main() -> int:
    print(best(lib.Box(3), lib.Box(4)))
    print(best(3, 2))
    d = Dir.Down(7)
    print(d.area())
    print(best(d, Dir.Up))
    s = Sq(3)
    print(s.twice())
    print(s.pair())
    print(both(s))
    print([1, 2].tag(1))
    b = true
    print(b.tag(0))
    f = s.tag
    print(f(9))
    print(await spawn d.area())
    print(await spawn both(s))
    print(same(["a"], "a"))
    print(same([s], s))
    print(lt(1.5, 2.5))
    print(sort([3, 1, 2]))
    print(sort(["b", "a"]))
    defer print(s.area())
    return 0
'''

EXPECTED = '''Box(n=4)
3
7
Dir.Down(7)
18
(Sq(w=3), Sq(w=3))
sq0
sq39
list3
b
sq9
7
sq0
sq39
true
true
true
[1, 2, 3]
["a", "b"]
9
'''

DEFS = '''trait S:
    def a(self, n: int) -> int

    def b(self) -> int:
        return self.a(1)

class C:
    x: int

def f[T: S](x: T) -> int:
    return x.b()

def show[T: Show](x: T) -> T:
    return x

def key[T: Hashable](x: T) -> T:
    return x

def less[T: Ord](x: T) -> T:
    return x

'''
MAIN = "def main() -> int:\n    return 0\n"


def _errors(src: str) -> list[tuple[str, str | None]]:
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize(src))))
    return [(d.message, d.help) for d in e.value.diagnostics]


def _build(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )


def _run(src: Path, out: Path, opt: str) -> str:
    build = _build(src, out, opt)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    return run.stdout


@pytest.mark.parametrize("opt", ["0", "2"])
def test_program(tmp_path, opt):
    (tmp_path / "lib.rw").write_text(LIB)
    src = tmp_path / "main.rw"
    src.write_text(PROGRAM)
    assert _run(src, tmp_path / "a", opt) == EXPECTED


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "traits.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


def test_impl_in_a_third_module(tmp_path):
    (tmp_path / "lib.rw").write_text(LIB)
    src = tmp_path / "main.rw"
    src.write_text("import lib\n\nimpl lib.Area for string:\n    def area(self) -> int:\n        return 1\n\n" + MAIN)
    build = _build(src, tmp_path / "a", "0")
    assert build.returncode == 1
    assert "`lib.Area` for `string` must be implemented in the module of the trait or of the type" in build.stderr


def test_names_stay_usable():
    analyze(parse(tokenize(
        "trait: int = 1\nimpl: int = 2\n"
        "def f(Self: int) -> int:\n    return trait + impl + Self\n"
        "class Show:\n    x: int\n" + MAIN)))


def test_format():
    src = "def f[T: Show + Ord, U](xs: List[T]) -> List[T]:\n    return xs[1:2]\n"
    assert format_source(src.replace("T: S", "T:S").replace("1:2", "1 : 2")) == src


@pytest.mark.parametrize("src, msg", [
    ("trait S:\n    def a() -> int\n", "method `a` of a trait must take `self`"),
    ("trait S:\n    def a(self, n: int = 1) -> int\n", "a method of a trait cannot have default arguments"),
    ("trait S:\n    def a(self) -> int\n    def a(self) -> int\n", "duplicate method `a`"),
    ("trait S:\n    x: int\n", "expected 'def', got IDENT ('x')"),
    ("impl S for int:\n    def a(self) -> int\n", "expected ':' to start method body, got NEWLINE ('\\\\n')"),
])
def test_syntax_errors(src, msg):
    with pytest.raises(ParserError) as e:
        parse(tokenize(src))
    assert e.value.message == msg


@pytest.mark.parametrize("src, msg, hint", [
    ("impl S for C:\n    pass\n", "`C` does not implement `a` of `S`", None),
    ("impl S for C:\n    def a(self) -> int:\n        return 1\n",
     "method `a` does not have the signature that `S` asks for", "write `def a(self, n: int) -> int:`"),
    ("impl S for C:\n    def zz(self) -> int:\n        return 1\n", "trait `S` has no method `zz`", None),
    ("impl S for void:\n    pass\n", "void cannot implement a trait", None),
    ("impl Eq for C:\n    pass\n", "`Eq` is a builtin trait and cannot be implemented",
     "a type has it if everything that it is made of has it"),
    ("impl Nope for C:\n    pass\n", "unknown trait: Nope", None),
    ("impl m.S for C:\n    pass\n", "module 'm' is not imported here", None),
    ("impl S for int:\n    def a(self, n: int) -> int:\n        return n\n" * 2, "`int` already implements `S`", None),
    ("class D:\n    a: int\nimpl S for D:\n    def a(self, n: int) -> int:\n        return n\n",
     "`D` already has a member `a`", "`x.a` could mean either; rename one of them"),
    ("trait C:\n    pass\n", "`C` is already a type or a trait", None),
    ("trait R:\n    def a(self) -> int\ndef g[T: S + R](x: T) -> T:\n    return x\n",
     "both `S` and `R` have a method `a`", None),
    ("def g(x: S) -> int:\n    return 0\n", "`S` is a trait, not a type", "use a type parameter: `def f[T: S](x: T)`"),
    ("trait R:\n    def a(self) -> int:\n        return self\n",
     "return type mismatch: expected `int`, found `Self`", "`Self` stands for any type that implements `R`"),
])
def test_declaration_errors(src, msg, hint):
    assert _errors(DEFS + src + MAIN) == [(msg, hint)]


@pytest.mark.parametrize("body, msg", [
    ("f(x)", "`T` does not implement `S`, which type parameter `T` of `f` needs"),
    ("x.a(1)", "nothing says that `T` has a `a`"),
])
def test_unbounded_errors(body, msg):
    [(got, _)] = _errors(f"{DEFS}def g[T](x: T) -> T:\n    {body}\n    return x\n{MAIN}")
    assert got == msg


def test_method_value_of_a_type_parameter():
    [(msg, _)] = _errors(f"{DEFS}def g[T: S](x: T) -> T:\n    m = x.a\n    return x\n{MAIN}")
    assert msg == "method `a` of `T` cannot be used as a value"


@pytest.mark.parametrize("call, msg, hint", [
    ("f(C(1))", "`C` does not implement `S`, which type parameter `T` of `f` needs", "add `impl S for C:`"),
    ("show([main])", "`List[Callable[[], int]]` does not implement `Show`, which type parameter `T` of `show` needs",
     "it contains `Callable[[], int]`"),
    ("key(C(1))", "`C` does not implement `Hashable`, which type parameter `T` of `key` needs", None),
    ("less((1, 2))", "`tuple[int, int]` does not implement `Ord`, which type parameter `T` of `less` needs", None),
    ("g: Callable[[C], int] = f", "`C` does not implement `S`, which type parameter `T` of `f` needs",
     "add `impl S for C:`"),
])
def test_call_errors(call, msg, hint):
    assert _errors(f"{DEFS}def main() -> int:\n    {call}\n    return 0\n") == [(msg, hint)]
