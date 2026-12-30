"""Constant expressions for constants and default values (spec 97)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent
MAIN = "\ndef main() -> int:\n    return 0\n"


def _errors(src: str) -> list[str]:
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize(src + MAIN))))
    return [d.message for d in e.value.diagnostics]


def _value(src: str, name: str = "X") -> object:
    mod = desugar_module(parse(tokenize(src + MAIN)))
    analyze(mod)
    return next(c.value.value for c in mod.constants if c.name == name)


@pytest.mark.parametrize("decl, value", [
    ("X: int = -7 / 2", -3),
    ("X: int = -7 % 2", -1),
    ("X: int = 7 / -2", -3),
    ("X: i8 = -128", -128),
    ("X: int = 1 << 63", -(2**63)),
    ("X: i8 = -16 >> 2", -4),
    ("X: u8 = ~1", 254),
    ("X: int = ~1", -2),
    ("X: u8 = 0xf0 & 0x3c | 1 ^ 3", 0x30 | 2),
    ("X: float = 1.0 / 0.0", float("inf")),
    ("X: float = -1.0 / 0.0", float("-inf")),
    ("X: float = -5.5 % 2.0", -1.5),
    ('X: bool = "a" < "b" and 1 in [1, 2] and "z" not in "abc"', True),
    ("X: bool = false and 1 / 0 == 1", False),   # the right side is not needed
    ("X: int = 1 if true else 1 / 0", 1),
    ("X: List[u8] = []", ()),
    ("X: Option[Option[int]] = Some(None)", ((),)),
    ('X: Result[int, string] = Err("a" + "b")', (False, "ab")),
    ("X: tuple[int, Bytes] = (1, b\"a\" + b\"b\")", (1, b"ab")),
    ("X: bool = [(1, 2)] == [(1, Y)]\nY: int = 2", True),
    ("enum E:\n    A\n    B(int)\n\nX: List[E] = [E.B(1 + 1), E.A]", ((1, (2,)), (0, ()))),
    ("enum E:\n    A\n    B\n\nX: E = E.B", 1),
])
def test_values(decl, value):
    assert _value(decl + "\n") == value


NOT_CONSTANT = "this is not a constant expression"


@pytest.mark.parametrize("src, messages", [
    ("A: int = B\nB: int = A + 1\nC: int = A\n", ["the value of constant `A` depends on itself"]),
    ("A: int = 1 / 0\nB: int = 1 % 0\nC: int = A\n", ["division by zero in a constant expression"] * 2),
    ("A: u8 = 200 + 100\n", ["`+` overflows `u8` in a constant expression"]),
    ("A: i8 = -128\nB: i8 = -A\n", ["`-` overflows `i8` in a constant expression"]),
    ("A: int = 1 << 64\n", ["shift count 64 is out of range for `int`"]),
    ("A: u8 = 300\n", ["integer literal `300` is out of range for `u8` (0..255)"]),
    ('A: int = len("a")\n', [NOT_CONSTANT]),
    ("A: Dict[string, int] = {}\n", [NOT_CONSTANT]),
    ("class P:\n    x: int\n\nA: P = P(1)\n", [NOT_CONSTANT]),
    ("A: Callable[[], int] = main\n", ["`main` is not a constant"]),
    ("A: int = 1 + 1.0\n", ["operator `+` requires same type on both sides, found `int` and `float`"]),
    ('A: List[int] = ["a"]\n', ["type mismatch: declared `List[int]`, value has type `List[string]`"]),
    ("def f(a: int, b: int = a) -> int:\n    return b\n", ["`a` is not a constant"]),
    ("def f(a: int = 1 / 0) -> int:\n    return a\n", ["division by zero in a constant expression"]),
    ('def f(a: Option[int] = Some("a")) -> int:\n    return 1\n',
     ["Some argument must be int, found `string`"]),
])
def test_errors(src, messages):
    assert _errors(src) == messages


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "const_expr.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_names_belong_to_the_defining_module(tmp_path, opt):
    """A default and a constant use the names of their own module, also when
    the caller has others with the same name."""
    (tmp_path / "conf.rw").write_text(
        "enum Mode:\n    Off\n    On(int)\n\n"
        "BASE: int = 10\n"
        "PORT: int = BASE + 1\n"
        "MODE: Mode = Mode.On(BASE)\n\n"
        "def port(p: int = PORT * 2, m: Mode = MODE) -> string:\n    return f\"{p} {m}\"\n")
    src = tmp_path / "a.rw"
    src.write_text(
        "import conf\nfrom conf import PORT as P\n\n"
        "BASE: int = 99\n"
        "NEXT: int = P + conf.PORT\n"
        "MODES: List[conf.Mode] = [conf.MODE, conf.Mode.On(BASE), conf.Mode.Off]\n\n"
        "def main() -> int:\n    print(conf.port())\n    print(NEXT)\n    print(MODES)\n    return 0\n")
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout.splitlines() == [
        "22 Mode.On(10)", "22", "[Mode.On(10), Mode.On(99), Mode.Off]"]


def test_arithmetic_agrees_with_the_running_program(tmp_path):
    cases = [(l, op, r) for l in (-9, -1, 0, 7, 100) for r in (-3, 2, 5) for op in ("+", "-", "*", "/", "%")]
    cases += [(l, op, r) for l in (-9, 7, 2**62) for r in (0, 1, 63) for op in ("<<", ">>")]
    cases += [(l, op, r) for l in (-9, 6) for r in (3, -1) for op in ("&", "|", "^")]
    consts = "".join(f"C{i}: int = {l} {op} {r}\n" for i, (l, op, r) in enumerate(cases))
    body = "".join(f"    assert_eq(C{i}, id({l}) {op} id({r}))\n" for i, (l, op, r) in enumerate(cases))
    src = tmp_path / "a.rw"
    src.write_text(f"{consts}\ndef id(n: int) -> int:\n    return n\n\ndef main() -> int:\n{body}    return 0\n")
    run = _run(src, tmp_path / "a", "0")
    assert (run.returncode, run.stderr) == (0, "")
