"""`match` as a value (spec 110)."""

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

PROGRAM = '''class P:
    v: string
    n: int

def pick[T](o: Option[T], d: T) -> T:
    return match o:
        case Some(x): x
        case None: d

def fail(why: string) -> Never:
    panic(why)

def nested(a: int, b: Option[int]) -> string:
    x = match a:
        case 1:
            y = match b:
                case Some(n):
                    total = 0
                    for i in range(n):
                        if i == 2:
                            continue
                        total += i
                    total
                case None: -1
            str(y)
        case 2: "two"
        case -5: fail("bad")
        case _:
            f: Callable[[int], int] = lambda q: q + a
            str(f(1))
    return x

def early(xs: List[int]) -> int:
    seen = 0
    while true:
        for x in xs:
            seen = match x:
                case 0: break
                case 3: return seen * 100
                case n:
                    while true:
                        break
                    seen + n
        return seen

def opt(k: int) -> Option[int]:
    r: Option[int] = match k:
        case 0: None
        case _: Some(k)
    return r

def small(k: int) -> u8:
    return match k:
        case 0: 255
        case _: 1 + 1

def nothing(k: int) -> void:
    m = match k:
        case 0: return
        case _: k
    print(m)

def main() -> int:
    print(pick(Some("a"), "b"))
    print(pick(None, 4))
    print(nested(1, Some(4)))
    print(nested(1, None))
    print(nested(2, None))
    print(nested(9, None))
    print(early([1, 2]))
    print(early([1, 2, 3]))
    print(early([1, 0, 9]))
    print(opt(0))
    print(opt(5))
    print(small(0))
    print(small(3))
    nothing(0)
    nothing(7)
    p = P("", 0)
    d: Dict[string, int] = {}
    p.v = match p.n:
        case 0: "zero"
        case _: "more"
    d["k"] = match p.v:
        case "zero": 10
        case _: 20
    print(p)
    print(d)
    t = match (1, "z"):
        case (1, s): 7, s
        case _: 0, ""
    print(t)
    g: Callable[[], int] = match t[0]:
        case 7: lambda: 70
        case _: lambda: 0
    print(g())
    return match true:
        case true: 0
        case false: 1
'''

EXPECTED = '''a
4
4
-1
two
10
3
300
1
None
Some(5)
255
2
7
P(v="zero", n=0)
{"k": 10}
(7, "z")
70
'''

NO_VALUE = ("a case of this match gives no value",
            "the last line of each `case` must be a value, `return`, `break`, `continue`, "
            "or a call that does not come back")


def _source(arms: str) -> str:
    lines = "".join(f"        {line}\n" for line in arms.split("\n"))
    return (f"def f(k: int, o: Option[int]) -> int:\n    x = match k:\n{lines}"
            "    print(x)\n    return 0\ndef main() -> int:\n    return 0\n")


def _errors(src: str) -> list[tuple[str, str | None]]:
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize(src))))
    return [(d.message, d.help) for d in e.value.diagnostics]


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
def test_program(tmp_path, opt):
    src = tmp_path / "main.rw"
    src.write_text(PROGRAM)
    assert _run(src, tmp_path / "a", opt) == EXPECTED


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "match_expr.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("arms, msg, hint", [
    ("case 1: 1\ncase 2: 2.5\ncase _: 3", "this case of the match has type `float`, expected `int`",
     "convert with `int(...)` (truncates toward zero)"),
    ("case 1: 1", "this match has no value for some `int` values",
     "add a `case _:` arm, or a `case` for the missing values"),
    ("case 1: 1\ncase _:\n    print(1)", *NO_VALUE),
    ("case 1: 1\ncase _:\n    if k == 2:\n        return 3", *NO_VALUE),
    ("case 1:\n    for i in range(2):\n        break\ncase _: 1", *NO_VALUE),
    ("case 1: return 1\ncase _: panic(\"a\")", "cannot assign a void value to `x`", None),
    ("case 1: zz\ncase _: 2", "undefined variable: zz", None),
    ("case 1:\n    defer print(1)\n    1\ncase _: 2", "defer is only allowed at the top level of a function", None),
    ("case 1: break\ncase _: 2", "`break` used outside of a loop", None),
])
def test_errors(arms, msg, hint):
    assert _errors(_source(arms)) == [(msg, hint)]


def test_enum_must_be_covered():
    src = ("enum E:\n    A\n    B\ndef f(e: E) -> int:\n    return match e:\n        case E.A: 1\n"
           "def main() -> int:\n    return 0\n")
    [(msg, _)] = _errors(src)
    assert msg == "this match has no value for `E.B`"


@pytest.mark.parametrize("src, msg", [
    ("x = 1 + match 1:\n        case _: 1", "unexpected token in expression: KW_MATCH"),
    ("match 1:\n        case _: print(1)", "expected NEWLINE, got IDENT ('print')"),
])
def test_only_as_a_whole_value(src, msg):
    with pytest.raises(ParserError) as e:
        parse(tokenize(f"def main() -> int:\n    {src}\n    return 0\n"))
    assert e.value.message == msg
