"""Bytes literals, indexing, slicing, `+`, iteration and text (spec 94)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import LexerError, TokenKind, tokenize
from rwc.parser import parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("literal, value", [
    (r'b"a\x00\xFF\n\""', b'a\x00\xff\n"'),
    ('b""', b""),
    ('b"""\n    a\n      "b"\n    """', b'a\n  "b"\n'),
])
def test_literals(literal, value):
    tok = tokenize(literal + "\n")[0]
    assert tok.kind == TokenKind.BYTES
    assert tok.value.encode("latin-1") == value


@pytest.mark.parametrize("literal, msg, col", [
    ('b"aé"', 'b"..." can contain only ASCII characters; write other bytes as `\\xNN`', 4),
    (r'b"\u{41}"', "unknown escape sequence: \\u", 3),
])
def test_literal_errors(literal, msg, col):
    with pytest.raises(LexerError) as e:
        tokenize(literal + "\n")
    assert (e.value.message, e.value.col) == (msg, col)


@pytest.mark.parametrize("body, msg", [
    ('    print(b"a" + "b")\n', "operator `+` requires same type on both sides, found `Bytes` and `string`"),
    ('    print(b"a" < b"b")\n',
     "`<` requires int or float on both sides, or two strings, found `Bytes` and `Bytes`"),
    ('    print(b"a" in b"ab")\n', "`in` on `Bytes` needs `u8` on the left, found `Bytes`"),
    ('    b = b"a"\n    b[0] = 1\n', "lists, strings and Bytes are immutable: cannot assign through an index"),
    ("    xs = [1, 2]\n    print(bytes_from_list(xs))\n",
     "bytes_from_list argument 1 must be List[u8], found `List[int]`"),
    ("    print(bytes_from_list([1, 300]))\n", "integer literal `300` is out of range for `u8` (0..255)"),
])
def test_errors(body, msg):
    with pytest.raises(CompileError) as e:
        analyze(desugar_module(parse(tokenize("def main() -> int:\n" + body + "    return 0\n"))))
    assert e.value.diagnostic.message == msg


def test_new_builtin_names_can_be_defined_by_the_program():
    src = "def list_from_bytes(x: int) -> int:\n    return x\n\ndef main() -> int:\n    return list_from_bytes(0)\n"
    analyze(desugar_module(parse(tokenize(src))))


def _build_run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "bytes_ops.rw"
    run = _build_run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("index", ["2", "-3"])
def test_index_out_of_range(tmp_path, index):
    src = tmp_path / "a.rw"
    src.write_text(f'def main() -> int:\n    b = b"ab"\n    print(b[{index}])\n    return 0\n')
    run = _build_run(src, tmp_path / "a", "2")
    assert run.returncode != 0 and run.stdout == ""
    assert run.stderr == "rw: Bytes index out of range\n"


def test_assert_eq_and_compound_text(tmp_path):
    src = tmp_path / "a.rw"
    src.write_text(
        "def main() -> int:\n"
        '    print({"k": [b"\\x7f\\x80"]})\n'
        '    assert_eq(b"ab\\xff", b"ab\\xfe")\n'
        "    return 0\n")
    run = _build_run(src, tmp_path / "a", "2")
    assert run.stdout == '{"k": [b"\\x7f\\x80"]}\n'
    assert 'left:  b"ab\\xff"' in run.stderr and 'right: b"ab\\xfe"' in run.stderr
