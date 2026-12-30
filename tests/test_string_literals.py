"""Escapes, raw strings and multi-line strings (spec 93)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.lexer import LexerError, TokenKind, tokenize

REPO = Path(__file__).resolve().parent.parent
Q = '"""'


def _value(literal: str) -> str:
    toks = [t for t in tokenize(literal + "\n") if t.kind == TokenKind.STRING]
    assert len(toks) == 1
    return toks[0].value


@pytest.mark.parametrize("literal, value", [
    (r'"\x00\x7F"', "\x00\x7f"),
    (r'"\u{0}\u{e9}\u{10ffff}\u{00004A}"', "\0é\U0010ffffJ"),
    (r'r"\n\\\"', r"\n\\" + "\\"),
    ('r""', ""),
    (f'{Q}{Q}', ""),
    (f'{Q}a"b""c{Q}', 'a"b""c'),
    (f'{Q}a\\"""b{Q}', 'a"""b'),
    (f'{Q} a\n  b{Q}', " a\n  b"),                      # starts on the first line: kept as written
    (f'{Q}\n    a\n      b\n    {Q}', "a\n  b\n"),
    (f'{Q}\n    a\n      b{Q}', "a\n  b"),
    (f'{Q}\n    a\n  {Q}', "  a\n"),                     # the closing quotes set the margin
    (f'{Q}\n  a\n    {Q}', "a\n"),
    (f'{Q}\n    a\n\n  \n    b\n    {Q}', "a\n\n\nb\n"),   # blank lines do not count
    (f'{Q}\n\ta\n\t\tb\n\t{Q}', "a\n\tb\n"),
    (f'{Q}\n\ta\n    b\n{Q}', "\ta\n    b\n"),            # tab and spaces have nothing in common
    (f'{Q}\n    \\tx\n    \\u{{20}}y\n    {Q}', "\tx\n y\n"),   # escapes are not indentation
    (f'r{Q}\n    \\d\n    {Q}', "\\d\n"),
    (f'{Q}\n{Q}', ""),
])
def test_values(literal, value):
    assert _value(literal) == value


@pytest.mark.parametrize("literal, msg, line, col, length", [
    (r'"ab\q"', r"unknown escape sequence: \q", 1, 4, 2),
    (r'"\x4"', r"`\x` needs two hexadecimal digits", 1, 2, 2),
    (r'"\xe9"', r"`\xe9` is not ASCII; write the character as `\u{e9}`", 1, 2, 4),
    (r'"\u00e9"', r"`\u` needs 1 to 6 hexadecimal digits in braces, like `\u{1F600}`", 1, 2, 2),
    (r'"\u{110000}"', r"`\u{110000}` is not a Unicode character", 1, 2, 10),
    (r'"\u{d800}"', r"`\u{d800}` is not a Unicode character", 1, 2, 8),
    ('r"abc', "unterminated string literal", 1, 1, 2),
    (f'x = {Q}a\nb"', "unterminated string literal", 1, 5, 3),
    (f'f{Q}a\nb', "unterminated f-string", 1, 1, 4),
    ('"a\\\nb"', "a line cannot end with `\\` in a string", 1, 3, 1),
    (f'{Q}\n  a\n  \\q{Q}', r"unknown escape sequence: \q", 3, 3, 2),
])
def test_errors(literal, msg, line, col, length):
    with pytest.raises(LexerError) as e:
        tokenize(literal + "\n")
    assert (e.value.message, e.value.line, e.value.col, e.value.length) == (msg, line, col, length)


def test_code_after_a_multi_line_string_keeps_its_position():
    toks = tokenize(f"def f() -> int:\n    s = {Q}\n  a\n{Q}\n    return 0\n")
    ret = next(t for t in toks if t.kind == TokenKind.KW_RETURN)
    assert (ret.line, ret.col) == (5, 5)
    assert [t.kind for t in toks].count(TokenKind.INDENT) == 1


def test_error_position_inside_a_multi_line_fstring(tmp_path):
    src = tmp_path / "a.rw"
    src.write_text(f"def main() -> int:\n    print(f{Q}\n        a\n          {{nope}}\n        {Q})\n    return 0\n")
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "check", str(src)], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 1 and "nope" in r.stderr and "a.rw:4:12" in r.stderr


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "string_literals.rw"
    out = tmp_path / "a"
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()
