"""Structural ==, print, str() and assert_eq on compound values (spec 88)."""

from __future__ import annotations

import os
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
TYPES = """
enum Color:
    Red
    Green

enum Tree:
    Leaf
    Node(List[Tree])

class P:
    x: int

class Req:
    body: Bytes
    p: ptr[u8]

class Holder:
    items: Dict[string, Option[Mutex]]

class Loop:
    next: Option[Loop]
    f: Callable[[int], int]

"""


def _error(body: str) -> str:
    src = TYPES + "def main() -> int:\n" + body + "    return 0\n"
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize(src))))
    return e.value.diagnostic.message


@pytest.mark.parametrize("body, msg", [
    ("    h = Holder({})\n    print(h == h)\n",
     "cannot compare `Holder` with `==`: it contains `Mutex`"),
    ("    x = Loop(None, lambda n: n)\n    print(x != x)\n",
     "cannot compare `Loop` with `!=`: it contains `Callable[[int], int]`"),
    ("    m = mutex_new()\n    print(m == m)\n", "cannot compare `Mutex` with `==`"),
    ("    print([1] == [\"a\"])\n", "`==` requires same type, found `List[int]` and `List[string]`"),
    ("    print([1] < [2])\n",
     "`<` requires int or float on both sides, or two strings, found `List[int]` and `List[int]`"),
    ("    h = Holder({})\n    print(h)\n", "print does not support `Holder`: it contains `Mutex`"),
    ("    print(str([bytes_from_str(\"a\")]))\n", "str does not support `List[Bytes]`: it contains `Bytes`"),
    ("    print(bytes_from_str(\"a\"))\n", "print does not support `Bytes`"),
    ("    b = [bytes_from_str(\"a\")]\n    assert_eq(b, b)\n",
     "assert_eq does not support `List[Bytes]`: it contains `Bytes`"),
])
def test_errors(body, msg):
    assert _error(body) == msg


def _build_run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "RW_WORKERS": "4"})


def _run(tmp_path: Path, src: str, opt: str = "2") -> subprocess.CompletedProcess:
    f = tmp_path / "main.rw"
    f.write_text(src)
    return _build_run(f, tmp_path / "a", opt)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "structural.rw"
    run = _build_run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


# Every line of the program is a comparison and its expected result, or a
# value and its expected text.
CASES = [
    ("[1, 2] == [1, 2, 3]", "false"),
    ("[1, 2] == [2, 1]", "false"),
    ("[1, 2] == []", "false"),
    ("[] == [1]", "false"),
    ("[[\"a\"], []] == [[\"a\"], []]", "true"),
    ("{1: \"a\"} == {1: \"b\"}", "false"),
    ("{1: \"a\"} == {2: \"a\"}", "false"),
    ("{1: \"a\", 2: \"b\"} == {1: \"a\"}", "false"),
    ("(1, 2.5, false) != (1, 2.5, true)", "true"),
    ("Some(1) == None", "false"),
    ("None == Some(1)", "false"),
    ("[Color.Red] == [Color.Green]", "false"),
    ("Tree.Node([Tree.Leaf]) == Tree.Node([Tree.Leaf])", "true"),
    ("Tree.Node([Tree.Leaf]) == Tree.Node([])", "false"),
    ("Tree.Node([]) == Tree.Leaf", "false"),
    ("P(1) == P(1)", "true"),
    ("P(1) == P(2)", "false"),
    ("[0.0 / zero] == [0.0 / zero]", "false"),   # NaN, as for floats
    ("[0.0] == [-0.0]", "true"),
    ("Req(bytes_from_str(\"a\"), ptr_null()) == Req(bytes_from_str(\"a\"), ptr_null())", "true"),
    ("Req(bytes_from_str(\"a\"), ptr_null()) == Req(bytes_from_str(\"b\"), ptr_null())", "false"),
    ("bytes8 == [1, 255]", "true"),
    ("bytes8", "[1, 255]"),
    ("small", "(-5, 18446744073709551615)"),
    ("[0.1, 2.0]", "[0.1, 2]"),
    ("[true]", "[true]"),
    ("{2: P(1), 1: P(2)}", "{2: P(x=1), 1: P(x=2)}"),
    ("[Color.Red]", "[Color.Red]"),
    ("Color.Red", "Color.Red"),
    ("[Some((1, \"é\\t\\\\\"))]", "[Some((1, \"é\\t\\\\\"))]"),
    ("Some(Some(1))", "Some(Some(1))"),
    ("str(\"plain\")", "plain"),
]


@pytest.mark.parametrize("opt", ["0", "2"])
def test_values(tmp_path, opt):
    lines = "".join(f"    print({e})\n" for e, _ in CASES)
    run = _run(tmp_path, TYPES + (
        "def main() -> int:\n"
        "    zero = 0.0\n"
        "    bytes8: List[u8] = [1, 255]\n"
        "    small: tuple[i8, u64] = (-5, 18446744073709551615)\n"
        f"{lines}    return 0\n"), opt)
    assert (run.returncode, run.stderr) == (0, "")
    got = dict(zip([e for e, _ in CASES], run.stdout.splitlines(), strict=True))
    assert got == dict(CASES)


# Cycles through a record and through a dict.
CYCLES = """
class N:
    id: int
    next: Option[N]

enum E:
    Leaf(int)
    Map(Dict[string, E])

def ring(ids: List[int]) -> N:
    first = N(ids[0], None)
    last = first
    for i in ids[1:]:
        n = N(i, None)
        last.next = Some(n)
        last = n
    last.next = Some(first)
    return first

def main() -> int:
    print(ring([1, 2]))
    print(ring([1, 2]) == ring([1, 2]))
    print(ring([1, 2]) == ring([1, 3]))
    print(ring([1, 1]) == ring([1, 1, 1]))   # both read 1, 1, 1, ... forever
    print(ring([1, 2]) == ring([1, 2, 1]))
    d: Dict[string, E] = {"n": E.Leaf(1)}
    d["self"] = E.Map(d)
    print(d)
    print(d == d)
    e: Dict[string, E] = {"n": E.Leaf(1)}
    e["self"] = E.Map(e)
    print(d == e)
    e["n"] = E.Leaf(2)
    print(d == e)
    shared = N(5, None)
    print([shared, shared])                  # shared, but not a cycle
    return 0
"""


@pytest.mark.parametrize("opt", ["0", "2"])
def test_cycles(tmp_path, opt):
    run = _run(tmp_path, CYCLES, opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout.splitlines() == [
        "N(id=1, next=Some(N(id=2, next=Some(N(...)))))",
        "true", "false", "true", "false",
        '{"n": E.Leaf(1), "self": E.Map({...})}', "true",
        "true", "false",
        "[N(id=5, next=None), N(id=5, next=None)]",
    ]


# Strings are built and compared on many fibers while collections run.
STRESS = """
class Rec:
    name: string
    vals: Dict[string, List[int]]

def make(n: int) -> Rec:
    return Rec("r" + str(n), {"a" + str(n): [n, n + 1], "b": []})

def work(n: int) -> int:
    bad = 0
    want = f"Rec(name=\\"r{n}\\", vals=" + "{" + f"\\"a{n}\\": [{n}, {n + 1}], \\"b\\": []" + "})"
    for i in range(50):
        r = make(n)
        if str(r) != want or r != make(n) or r == make(n + 1):
            bad += 1
        if i % 10 == 0:
            gc_collect()
    return bad

def main() -> int:
    futs: List[Future[int]] = []
    for n in range(40):
        futs = list_push(futs, spawn work(n))
    total = 0
    for b in await_all(futs):
        total += b
    print(total)
    return 0
"""


def test_concurrent_with_gc(tmp_path):
    run = _run(tmp_path, STRESS)
    assert (run.returncode, run.stdout, run.stderr) == (0, "0\n", "")


def test_assert_eq_shows_both_values(tmp_path):
    run = _run(tmp_path, TYPES + "def main() -> int:\n    assert_eq([P(1)], [P(2)])\n    return 0\n")
    line = TYPES.count("\n") + 2
    assert run.returncode == 1
    assert run.stderr == (
        f"rw: assert_eq failed in main (line {line})\n  left:  [P(x=1)]\n  right: [P(x=2)]\n")


def test_assert_eq_points_at_the_difference_of_long_values(tmp_path):
    run = _run(tmp_path, (
        "def main() -> int:\n    a: List[string] = []\n    b: List[string] = []\n"
        "    for i in range(40):\n        a = list_push(a, f\"é{i}\")\n"
        "        b = list_push(b, f\"é{i if i != 20 else 99}\")\n"
        "    assert_eq(a, b)\n    return 0\n"))
    assert run.returncode == 1
    tail = run.stderr.split("  first difference:\n")[1].splitlines()
    assert [t[:7] for t in tail] == ["  - ...", "  + ..."]
    assert '"é20"' in tail[0] and '"é99"' in tail[1]


def test_assert_eq_takes_a_literal_on_either_side(tmp_path):
    run = _run(tmp_path, (
        "def f(ok: bool) -> Result[int, string]:\n"
        "    if ok:\n        return Ok(1)\n    return Err(\"no\")\n"
        "def main() -> int:\n    assert_eq(f(true), Ok(1))\n    assert_eq(Err(\"no\"), f(false))\n"
        "    return 0\n"))
    assert (run.returncode, run.stderr) == (0, "")
