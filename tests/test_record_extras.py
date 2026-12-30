"""Field defaults, static methods and methods as values (spec 98)."""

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
P = (
    "class P:\n    x: int\n\n"
    "    def get(self) -> int:\n        return self.x\n\n"
    "    def of(n: int) -> P:\n        return P(n)\n\n"
)


def _main(body: str) -> str:
    return P + "def main() -> int:\n" + body + "    return 0\n"


@pytest.mark.parametrize("src, msg", [
    (_main("    P(1).of(2)\n"), "`of` is a static method; call it as `P.of(...)`"),
    (_main("    p = P(1)\n    p.of(2)\n"), "`of` is a static method; call it as `P.of(...)`"),
    (_main("    print(P.get())\n"), "`get` is a method of P and needs a record: `x.get(...)`"),
    (_main("    f = P.get\n"), "`get` is a method of P and needs a record: `x.get(...)`"),
    (_main("    P.nope()\n"), "P has no static method `nope`"),
    (_main("    P.of()\n"), "`of` expects 1 argument(s), got 0"),
    (_main("    p = P(1)\n    f = p.nope\n"), "P has no field `nope`"),
    (_main("    p = P(1)\n    p.get = lambda: 1\n"), "P has no field `get`"),
    (_main("    p = P(1)\n    f: Callable[[int], int] = p.get\n"),
     "type mismatch: declared `Callable[[int], int]`, value has type `Callable[[], int]`"),
    ("class Q:\n    a: int = 1\n    b: int\n\n" + _main(""), "a field without a default follows one with a default"),
    ('class Q:\n    a: int = "x"\n\n' + _main(""), "default value of `a` must be int, found `string`"),
    ("class Q:\n    a: Dict[string, int] = {}\n\n" + _main(""), "this is not a constant expression"),
    ("class Q:\n    a: int\n    b: int = 1\n\n" + _main("    print(Q())\n"), "`Q` missing argument `a`"),
    ("class Q:\n    f: int\n\n    def f() -> int:\n        return 1\n\n" + _main(""),
     "`f` is both a field and a method of Q"),
])
def test_errors(src, msg):
    with pytest.raises((CompileError, ParserError)) as e:
        analyze(desugar_module(parse(tokenize(src))))
    assert (e.value.diagnostic.message if isinstance(e.value, CompileError) else e.value.message) == msg


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "record_extras.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_classes_of_other_modules(tmp_path, opt):
    (tmp_path / "geo.rw").write_text(
        "UNIT: int = 7\n\n"
        "class Box:\n    w: int = UNIT\n    label: string = \"b\"\n\n"
        "    def square(n: int = UNIT) -> Box:\n        return Box(n)\n\n"
        "    def fail() -> Never:\n        panic(\"no box\")\n\n"
        "    def area(self, h: int = 2) -> int:\n        return self.w * h\n")
    src = tmp_path / "a.rw"
    src.write_text(
        "import geo\nfrom geo import Box as B\n\n"
        "def pick(n: int) -> geo.Box:\n"
        "    if n > 0:\n        return geo.Box.square(n)\n"
        "    B.fail()\n\n"
        "def main() -> int:\n"
        "    print(geo.Box())\n"
        "    print(geo.Box.square().w + B.square(n=1).w)\n"
        "    make = geo.Box.square\n"
        "    area: Callable[[int], int] = make(3).area\n"
        "    print(area(5))\n"
        "    print(await spawn geo.Box.square(4))\n"
        "    print(pick(0))\n"
        "    return 0\n")
    run = _run(src, tmp_path / "a", opt)
    assert run.stdout.splitlines() == ['Box(w=7, label="b")', "8", "15", 'Box(w=4, label="b")']
    assert (run.returncode, run.stderr) == (1, "rw: panic in Box.fail (line 11): no box\n")


def test_a_method_value_keeps_its_record_alive(tmp_path):
    src = tmp_path / "a.rw"
    src.write_text(
        "class C:\n    xs: List[int]\n\n    def total(self) -> int:\n"
        "        s = 0\n        for x in self.xs:\n            s += x\n        return s\n\n"
        "def make(n: int) -> Callable[[], int]:\n    return C([n, n + 1]).total\n\n"
        "def main() -> int:\n"
        "    fs: List[Callable[[], int]] = []\n"
        "    for i in range(1000):\n        fs = list_push(fs, make(i))\n"
        "    gc_collect()\n"
        "    for i in range(1000):\n        _junk = [i, i, i]\n"
        "    sum = 0\n"
        "    for f in fs:\n        sum += f()\n"
        "    print(sum)\n    return 0\n")
    run = _run(src, tmp_path / "a", "2")
    assert (run.returncode, run.stdout) == (0, "1000000\n"), run.stderr
