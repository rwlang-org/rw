"""Debug information, `rwc build -g` (spec 120)."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys

import pytest
from llvmlite import binding, ir

from rwc.debuginfo import _offsets
from rwc.irgen import generate
from rwc.loader import load_program
from rwc.sema import analyze_program

from .test_generics import REPO

PROGRAM = '''enum Color:
    Red
    Green

class Node:
    name: string
    next: Option[Node]

def half(x: int, by: int) -> int:
    for i in range(2):
        y = i * x
        print(y)
    q: int = x / by
    return q

def work(n: int) -> int:
    c = Color.Green
    node = Node("leaf", None)
    ok: Result[float, string] = Ok(1.5)
    parts = (n, [true])
    match Some(n):
        case Some(v):
            return half(v, 2)
        case None:
            return 0

def main() -> int:
    t = spawn work(10)
    g: Callable[[int], int] = lambda a: a + 1
    print(g(1))
    print(await t)
    return 0
'''


def _ir(path, debug="plain"):
    program = load_program(path.read_text(), str(path))
    return str(generate(program, analyze_program(program, str(path)), debug=debug))


def _build(path, out, *args):
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "build", str(path), "-o", str(out), "-W", "no-unused-variable",
                        *args], capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0 and not r.stderr, r.stderr   # clang warns about invalid debug information
    return out


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "p.rw"
    path.write_text(PROGRAM)
    return path


def _node(text, number):
    return re.search(rf"^!{number} = (.*)$", text, re.M)[1]


def _variables(text):
    """Each local: its name, the line it is declared on, and its type."""
    out = {}
    for m in re.finditer(r"!DILocalVariable\((.*)\)", text):
        fields = dict(re.findall(r"(\w+): (\"[^\"]*\"|[^,]+)", m[1]))
        out[fields["name"].strip('"')] = (int(fields["line"]), _node(text, fields["type"][1:]))
    return out


def test_locals_and_types(source):
    found = _variables(_ir(source))
    assert {n: line for n, (line, _) in found.items()} == {
        "x": 9, "by": 9, "i": 10, "y": 11, "q": 13, "n": 16, "c": 17, "node": 18, "ok": 19, "parts": 20, "v": 23,
        "t": 28, "g": 29, "a": 29}
    assert "DIBasicType" in found["x"][1] and "DW_TAG_enumeration_type" in found["c"][1]
    assert 'name: "Result[float, string]"' in found["ok"][1] and "size: 256" in found["ok"][1]


def test_blocks_are_scopes(source):
    text = _ir(source)
    scope = re.search(r'!DILocalVariable\([^)]*name: "y"[^)]*\)', text)[0]
    assert "distinct !DILexicalBlock" in _node(text, re.search(r"scope: !(\d+)", scope)[1])
    scope = re.search(r'!DILocalVariable\([^)]*name: "q"[^)]*\)', text)[0]
    assert "distinct !DISubprogram" in _node(text, re.search(r"scope: !(\d+)", scope)[1])


@pytest.mark.parametrize("name", ["closures.rw", "generic_types.rw", "traits.rw", "select.rw", "comprehension.rw",
                                  "match_expr.rw", "directory_module.rw", "enum_payload.rw"])
def test_llvm_accepts_it(name):
    path = REPO / "examples" / name
    text = _ir(path)
    mod = binding.parse_assembly(text)
    mod.verify()
    # LLVM drops debug information that it finds invalid.
    assert str(mod).count("!DISubprogram(") == text.count("!DISubprogram(") > 1


def test_only_with_the_option(source):
    program = load_program(PROGRAM, str(source))
    assert "!DI" not in str(generate(program, analyze_program(program, str(source))))
    assert "isOptimized: true" in _ir(source, "optimized") and "isOptimized: false" in _ir(source)


def test_files_of_a_directory_module():
    text = _ir(REPO / "examples" / "directory_module.rw")
    fn = re.search(r'!DISubprogram\([^)]*name: "side"[^)]*\)', text)[0]
    line = (REPO / "examples/geometry/shape.rw").read_text().splitlines().index(
        "def side(from_: Coord, to: Coord) -> float:") + 1
    assert f"line: {line}," in fn and 'filename: "shape.rw"' in _node(text, re.search(r"file: !(\d+)", fn)[1])


def test_layout():
    i8, i64, ptr = ir.IntType(8), ir.IntType(64), ir.IntType(8).as_pointer()
    inner = ir.LiteralStructType([i8, ir.IntType(16)])
    assert _offsets(ir.LiteralStructType([i8, i64, i8, ir.IntType(32), ptr])) == ([0, 64, 128, 160, 192], 256, 64)
    assert _offsets(ir.LiteralStructType([i8, inner, ir.DoubleType()])) == ([0, 16, 64], 128, 64)


@pytest.mark.parametrize("opt", [[], ["-O2"]])
def test_the_program_does_the_same(source, tmp_path, opt):
    r = subprocess.run([str(_build(source, tmp_path / "p", "-g", *opt))], capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout) == (0, "2\n0\n10\n5\n")


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("lldb"), reason="needs lldb on macOS")
def test_lldb_finds_lines(source, tmp_path):
    exe = _build(source, tmp_path / "p", "-g")
    r = subprocess.run(["lldb", "-b", "-o", "b p.rw:13", "-o", "image lookup -t Node", str(exe)],
                       capture_output=True, text=True, timeout=60)
    assert "rw_user_half" in r.stdout and "at p.rw:13:14" in r.stdout, r.stdout


@pytest.mark.skipif(not shutil.which("gdb"), reason="needs gdb")
def test_gdb_session(source, tmp_path):
    exe = _build(source, tmp_path / "p", "-g")
    commands = ["b p.rw:13", "run", "bt 2", "next", "p q", "up", "p c", "p node->name.ptr", "p parts._0 + 1", "p v"]
    r = subprocess.run(["gdb", "-batch", *(a for c in commands for a in ("-ex", c)), str(exe)],
                       capture_output=True, text=True, timeout=60)
    if "ptrace" in r.stderr:
        pytest.skip("debugging is not allowed here")
    assert "rw_user_half (x=10, by=2) at " in r.stdout, r.stdout + r.stderr
    for value in ("$1 = 5", "$2 = Green", '"leaf"', "$4 = 11", "$5 = 10"):
        assert value in r.stdout, r.stdout
