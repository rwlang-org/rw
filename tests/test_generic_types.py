"""Generic records and enums (spec 115)."""

from __future__ import annotations

import pytest

from rwc.formatter import format_source

from .test_generics import REPO, _analyze, _errors, _run

BOX = '''class Box[T]:
    value: T
    note: Option[T] = None
    tag: string = "box"

    def get(self, _extra: Option[T] = None) -> T:
        return self.value

    def map_to_list(self, f: Callable[[T], T]) -> List[T]:
        return [f(self.value), self.value]

    def empty() -> Box[Option[T]]:
        return Box(None)

    def close(self) -> void:
        print("close " + self.tag)

enum Either[L, R]:
    Left(L)
    Right(R)
    Neither
'''

PROGRAM = '''import box
from box import Either, Box as B

type IntBox = box.Box[int]

class Shape:
    side: int

trait Named:
    def name(self) -> string
    def loud(self) -> string:
        return self.name() + "!"

impl Named for B[int]:
    def name(self) -> string:
        return "intbox " + str(self.value)

impl Named for Either[int, string]:
    def name(self) -> string:
        return "either"

class Reg[K: Hashable, V]:
    m: Dict[K, V]

    def put(self, k: K, v: V) -> Reg[K, V]:
        self.m[k] = v
        return self

    def find(self, k: K) -> Option[V]:
        return dict_get(self.m, k)

class Link[T]:
    value: T
    next: Option[Link[T]] = None

def length[T](l: Option[Link[T]]) -> int:
    n = 0
    while true:
        match l:
            case Some(x):
                n += 1
                l = x.next
            case None:
                break
    return n

def describe[T: Named](x: T) -> string:
    return x.loud()

def swap[L, R](e: Either[L, R]) -> Either[R, L]:
    return match e:
        case Either.Left(x): Either.Right(x)
        case Either.Right(x): Either.Left(x)
        case Either.Neither: Either.Neither

def pick(b: bool) -> Either[int, string]:
    if b:
        return Either.Left(1)
    return Either.Right("r")

def main() -> int:
    b: IntBox = box.Box(3)
    print(b)
    print(b.get())
    print(b.map_to_list(lambda x: x + 1))
    f = b.map_to_list
    print(f(lambda x: x * 2))
    e: B[Option[string]] = B.empty()
    print(e)
    e2: B[Option[u8]] = box.Box.empty()
    print(e2.tag)
    print(b.loud())
    print(describe(b))
    print(describe(pick(true)))
    with B("res", tag="r") as r:
        print(r.get())
    print([swap(pick(false)), swap(pick(true)), Either.Neither])
    print(pick(true) == Either.Left(1))
    print(pick(true) == Either.Neither)
    x: Either[u8, float] = Either.Left(3)
    y: Either[u8, float] = box.Either.Right(3.5)
    print([x, y])
    r2: Reg[string, int] = Reg({})
    r2.put("a", 1).put("b", 2)
    print(r2.find("b"))
    d: Dict[Either[int, string], int] = {Either.Left(1): 5}
    print(d[pick(true)])
    l = Link(1, Some(Link(2)))
    print(length(Some(l)))
    print(l)
    h = spawn b.get()
    print(await h)
    s: B[Shape] = B(Shape(2))
    s.value.side = 9
    print(s.get().side)
    c: Channel[B[int]] = chan_new(1)
    chan_send(c, b)
    print(chan_recv(c))
    if case Either.Left(v) = pick(true):
        print(v)
    print(B(B(1)).value.value)
    return 0
'''

EXPECTED = '''Box(value=3, note=None, tag="box")
3
[4, 3]
[6, 3]
Box(value=None, note=None, tag="box")
box
intbox 3!
intbox 3!
either!
res
close r
[Either.Left("r"), Either.Right(1), Either.Neither]
true
false
[Either.Left(3), Either.Right(3.5)]
Some(2)
5
2
Link(value=1, next=Some(Link(value=2, next=None)))
3
9
Some(Box(value=3, note=None, tag="box"))
1
1
'''


@pytest.mark.parametrize("opt", ["0", "2"])
def test_program(tmp_path, opt):
    (tmp_path / "box.rw").write_text(BOX)
    src = tmp_path / "main.rw"
    src.write_text(PROGRAM)
    assert _run(src, tmp_path / "a", opt) == EXPECTED


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "generic_types.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


TYPES = '''class S[T]:
    v: T
    def g(self) -> T:
        return self.v
    def mk(x: T) -> S[T]:
        return S(x)
    def none() -> int:
        return 1
enum E[T]:
    A
    B(T)
class P:
    x: int
class K[T: Hashable]:
    v: T
trait Q:
    def g(self) -> int
'''
MAIN = "def main() -> int:\n    return 0\n"
NOT_HASHABLE = "`List[int]` does not implement `Hashable`, which type parameter `T` of `K` needs"


@pytest.mark.parametrize("line, msg", [
    ("x: S = S(1)", "`S` needs 1 type argument, got 0"),
    ("x: S[int, int] = S(1)", "`S` needs 1 type argument, got 2"),
    ("x: P[int] = P(1)", "`P` takes no type arguments"),
    ("x: S[void] = S(1)", "a type argument cannot be void"),
    ("x = S(print(1))", "a type argument cannot be void"),
    ("x = E.A", "cannot infer type parameter `T` of `E.A`"),
    ("x = E.B(None)", "cannot infer type parameter `T` of `E.B`"),
    ("x = S([])", "cannot infer type parameter `T` of `S`"),
    ("x = S({})", "cannot infer type parameter `T` of `S`"),
    ("print(S.none())", "cannot infer type parameter `T` of `S.none`"),
    ("x: S[int] = S(\"a\")", "type mismatch: declared `S[int]`, value has type `S[string]`"),
    ("print(S(1) == S(\"a\"))", "`==` requires same type, found `S[int]` and `S[string]`"),
    ("x = K([1])", NOT_HASHABLE),
    ("x: K[List[int]] = K([1])", NOT_HASHABLE),
    ("x = S.mk", "static method `mk` of the generic class `S` cannot be used as a value"),
    ("print(S(1).nope())", "S[int] has no field or method `nope`"),
    ("print(E.B)", "variant `E.B` carries 1 value(s)"),
    ("print(E.A(1))", "variant `E.A` carries no value"),
    ("print(S.mk(1, 2))", "mk takes 1 arguments, got 2"),
])
def test_use_errors(line, msg):
    assert [m for m, _ in _errors(TYPES + f"def main() -> int:\n    {line}\n    return 0\n")] == [msg]


@pytest.mark.parametrize("src, msg", [
    ("class N[T]:\n    n: Option[N[List[T]]]\n", "`N` contains itself with ever larger types"),
    ("enum N[T]:\n    X(List[N[tuple[T, T]]])\n    Y\n", "`N` contains itself with ever larger types"),
    ("class A[T]:\n    b: Option[B[List[T]]]\nclass B[T]:\n    a: Option[A[T]]\n",
     "`A` contains itself with ever larger types"),
    ("class D[P]:\n    d: int\n", "type parameter `P` has the name of a type"),
    ("class D[T: Nope]:\n    d: int\n", "unknown trait: Nope"),
    ("class D[T]:\n    d: T = 1\n", "default value of `d` must be T, found `int`"),
    ("class D[T]:\n    d: T\n    def f(self) -> string:\n        return str(self.d)\n", "str does not support `T`"),
    ("class D[T]:\n    d: Dict[T, int]\n", 
     "Dict keys must be integers, bool, string, enums or tuples of them, found `T`"),
    ("impl Q for S:\n    def g(self) -> int:\n        return 1\n", "`S` needs 1 type argument, got 0"),
    ("impl Q for S[int]:\n    def g(self) -> int:\n        return 1\n", "`S[int]` already has a member `g`"),
    ("def f[T](k: K[T]) -> int:\n    return 1\n",
     "`T` does not implement `Hashable`, which type parameter `T` of `K` needs"),
    ("def f(o: Option[int]) -> void:\n    match o:\n        case E.B(x):\n            print(x)\n",
     "pattern of type `E` cannot match a `Option[int]`"),
])
def test_definition_errors(src, msg):
    assert msg in [m for m, _ in _errors(TYPES + src + MAIN)]


def test_type_that_grows_in_a_method():
    src = ("class R[T]:\n    v: T\n    def deep(self, n: int) -> int:\n"
           "        return 0 if n == 0 else R([self.v]).deep(n - 1)\n"
           "def main() -> int:\n    return R(1).deep(3)\n")
    assert _errors(src)[0][0].startswith("`R.deep` calls itself with ever larger types")


def test_missing_case_is_shown_as_a_pattern():
    src = TYPES + "def f(e: E[int]) -> void:\n    match e:\n        case E.A:\n            pass\n" + MAIN
    assert [w.message for w in _analyze(src).warnings] == [
        "match does not cover every value: `E.B(_)` is not matched"]


def test_unused_methods_are_not_compiled():
    src = TYPES + "def main() -> int:\n    x = S(1)\n    return x.v\n"
    assert _analyze(src).instances == []


def test_format():
    src = "class A[K:Hashable+Show,V]:\n    d: Dict[ K,V ]\n\nenum B[T :Show]:\n    X( A[int,T] )\n"
    assert format_source(src) == (
        "class A[K: Hashable + Show, V]:\n    d: Dict[K, V]\n\nenum B[T: Show]:\n    X(A[int, T])\n")
