"""Dict keys of any hashable type (spec 90)."""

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
ALLOWED = "Dict keys must be integers, bool, string, enums or tuples of them, found "


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src + "def main() -> int:\n    return 0\n"))))


@pytest.mark.parametrize("decl, msg", [
    ("def f(d: Dict[float, int]) -> void:\n    return\n", "`float`"),
    ("def f(d: Dict[tuple[int, float], int]) -> void:\n    return\n",
     "`tuple[int, float]`: it contains `float`"),
    ("def f(d: Dict[List[int], int]) -> void:\n    return\n", "`List[int]`"),
    ("class P:\n    x: int\n\ndef f(d: Dict[P, int]) -> void:\n    return\n", "`P`"),
    # The payload is declared after the type that uses the enum as a key.
    ("class C:\n    d: Dict[E, int]\n\nenum E:\n    A(float)\n\n", "`E`: it contains `float`"),
    ("type D = Dict[E, int]\n\nenum E:\n    A(List[E])\n\n", "`E`: it contains `List[E]`"),
    ("enum E:\n    A(Dict[E, int])\n\n", "`E`: it contains `Dict[E, int]`"),
    ("def f() -> void:\n    d = {(1, 2.5): 1}\n", "`tuple[int, float]`: it contains `float`"),
])
def test_unhashable(decl, msg):
    with pytest.raises(CompileError) as e:
        _analyze(decl)
    assert e.value.diagnostic.message == ALLOWED + msg


def test_enum_key_declared_before_its_payload():
    _analyze("class C:\n    d: Dict[E, int]\n\nenum E:\n    A(int, E)\n    B\n\n")


def test_key_type_mismatch():
    with pytest.raises(CompileError) as e:
        _analyze("def f(d: Dict[tuple[int, u8], int]) -> int:\n    return d[(1, true)]\n")
    assert "key must be tuple[int, u8], found `tuple[int, bool]`" in e.value.diagnostic.message


def _build_run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "RW_WORKERS": "4"})


def _run(tmp_path: Path, src: str, opt: str) -> subprocess.CompletedProcess:
    f = tmp_path / "main.rw"
    f.write_text(src)
    return _build_run(f, tmp_path / "a", opt)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "dict_keys.rw"
    run = _build_run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


# The same random sets and removals on an int-keyed dict and on dicts keyed by
# other types: every lookup, the size and the order must agree. Key and value
# sizes that are not multiples of 8 exercise the entry layout.
RANDOM = """
enum K:
    Num(i16)
    Text(string, bool)
    Two(K, K)

def make(n: int) -> K:
    if n % 3 == 0:
        return K.Num(i16(n - 300))
    if n % 3 == 1:
        return K.Text("t" + str(n / 2), n % 2 == 0)
    return K.Two(K.Num(i16(n)), K.Text("", false))

def check(seed: int) -> int:
    ref: Dict[int, int] = {}
    small: Dict[tuple[u8, i32, bool], u8] = {}
    text: Dict[tuple[string, u64], string] = {}
    tree: Dict[K, i16] = {}
    x = seed
    bad = 0
    for step in range(4000):
        x = (x * 1103515245 + 12345) & 2147483647
        n = (x >> 8) % 600
        a = (u8(n % 7), i32(0 - n), n % 2 == 0)
        b = ("k" + str(n), u64(n))
        c = make(n)
        if (x >> 4) % 3 == 0:
            r = dict_remove(ref, n)
            if dict_remove(small, a) != r or dict_remove(text, b) != r or dict_remove(tree, c) != r:
                bad += 1
        else:
            ref[n] = step
            small[a] = u8(step)
            text[b] = str(step)
            tree[c] = i16(step)
        if step % 1000 == 0:
            gc_collect()
    if len(small) != len(ref) or len(text) != len(ref) or len(tree) != len(ref):
        bad += 1
    for n in range(600):
        a = (u8(n % 7), i32(0 - n), n % 2 == 0)
        if (n in ref) != (a in small) or (n in ref) != (make(n) in tree):
            bad += 1
        if n in ref:
            v = ref[n]
            if small[a] != u8(v) or text[("k" + str(n), u64(n))] != str(v) or tree[make(n)] != i16(v):
                bad += 1
    order: List[u64] = []
    for k in text:
        order = list_push(order, k[1])
    want: List[u64] = []
    for k in ref:
        want = list_push(want, u64(k))
    if order != want:
        bad += 1
    return bad

def main() -> int:
    futs: List[Future[int]] = []
    for i in range(8):
        futs = list_push(futs, spawn check(i * 7919 + 1))
    print(await_all(futs))
    return 0
"""


@pytest.mark.parametrize("opt", ["0", "2"])
def test_agrees_with_int_keys(tmp_path, opt):
    run = _run(tmp_path, RANDOM, opt)
    assert (run.returncode, run.stdout, run.stderr) == (0, "[0, 0, 0, 0, 0, 0, 0, 0]\n", "")


@pytest.mark.parametrize("key, value, shown", [
    ("tuple[int, string]", '(1, "a")', '(1, "a")'),
    ("u64", "18446744073709551615", "18446744073709551615"),
    ("int", "-1", "-1"),
])
def test_missing_key_is_shown(tmp_path, key, value, shown):
    run = _run(tmp_path, f"def main() -> int:\n    d: Dict[{key}, int] = {{}}\n    print(d[{value}])\n    return 0\n", "2")
    assert run.returncode != 0
    assert run.stderr.startswith(f"rw: dict key not found: {shown}\n")
