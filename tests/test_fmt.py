"""`rwc fmt` (spec 104)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.formatter import format_source
from rwc.lexer import tokenize

REPO = Path(__file__).resolve().parent.parent
FILES = sorted([*(REPO / "stdlib").rglob("*.rw"), *(REPO / "examples").rglob("*.rw")])
# Shows that indentation inside brackets is free.
UNFORMATTED = {"multiline.rw"}


def _expr(text: str) -> str:
    """`text` as formatted in a statement."""
    out = format_source(f"def f() -> void:\n  x = {text}\n")
    return out.split(" = ", 1)[1][:-1]


@pytest.mark.parametrize("src, want", [
    ("1+2*-3", "1 + 2 * -3"),
    ("a-1 if a<-1 else - a", "a - 1 if a < -1 else -a"),
    ("( a )[ 1 : -1 ]", "(a)[1:-1]"),
    ("a[ : ]+b[i+1 :]", "a[:] + b[i + 1:]"),
    ("f (x , key = -1,ys=[ 1,2 ])", "f(x, key=-1, ys=[1, 2])"),
    ("{ 1 :[ 2 ] , 3: [] }", "{1: [2], 3: []}"),
    ("[lambda : (1), lambda a,b:a[1:2]]", "[lambda: (1), lambda a, b: a[1:2]]"),
    ("[ y for y in(1,2) if not(y==1) ]", "[y for y in (1, 2) if not (y == 1)]"),
    ("g()? . h", "g()?.h"),
    ("a<<1|~b&0xFF", "a << 1 | ~b & 0xFF"),
    ("await  spawn f( )", "await spawn f()"),
    ('f"{a+1:>4}"+r"\\d"  + b"\\x00"', 'f"{a+1:>4}" + r"\\d" + b"\\x00"'),
    ("int( 1.50 )-1_000", "int(1.50) - 1_000"),
])
def test_expressions(src, want):
    assert _expr(src) == want


@pytest.mark.parametrize("src, want", [
    # Definitions: `=` of a default has spaces, that of a keyword argument has none.
    ("def f(a:int=1,p:P=P(x = 2))->Dict[string,int]:\n  return {}\n",
     "def f(a: int = 1, p: P = P(x=2)) -> Dict[string, int]:\n    return {}\n"),
    ('extern "c"  def  puts( s:ptr[u8] )->i32\n', 'extern "c" def puts(s: ptr[u8]) -> i32\n'),
    # Blank lines: one around top-level blocks, at most one elsewhere, none after a header.
    ("\n\nimport a\nX:int=1\ndef f() -> void:\n\n  pass\n\n\n  pass\ndef g() -> void:\n  pass\nY: int = 2\n\n\n",
     "import a\nX: int = 1\n\ndef f() -> void:\n    pass\n\n    pass\n\ndef g() -> void:\n    pass\n\nY: int = 2\n"),
    # Line breaks inside brackets stay; the indentation follows the opening line.
    ("def f() -> void:\n  g(1,\n      [2,\n   3],\n         k=4\n      )\n",
     "def f() -> void:\n    g(1,\n        [2,\n            3],\n        k=4\n    )\n"),
    # Comments.
    ("#a  \ndef f() -> void: #b\n  # c\n  x = 1    # d\n  yy = 22  # e\n  z=1# f\n  # end of f\n# g\ndef g() -> void:\n  pass\n",
     "#a\ndef f() -> void:  #b\n    # c\n    x = 1    # d\n    yy = 22  # e\n    z = 1  # f\n    # end of f\n\n"
     "# g\ndef g() -> void:\n    pass\n"),
    ("def f() -> void:\n  if a:\n    pass\n    # in if\n  # in f\n  else:\n    pass\n# after\n",
     "def f() -> void:\n    if a:\n        pass\n        # in if\n    # in f\n    else:\n        pass\n# after\n"),
    ("X: List[int] = [ # first\n 1, # one\n # two\n 2\n ] # end\n",
     "X: List[int] = [  # first\n    1,  # one\n    # two\n    2\n]  # end\n"),
    # Strings over several lines are left alone.
    ('def f() -> void:\n  x = """\n  a  b\n    """\n  y=1\n',
     'def f() -> void:\n    x = """\n  a  b\n    """\n    y = 1\n'),
    ("# only a comment", "# only a comment\n"),
    ("", ""),
])
def test_layout(src, want):
    out = format_source(src)
    assert out == want
    assert format_source(out) == out


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_repository_files(path):
    """The files here are formatted, and a different layout gives the same file."""
    src = path.read_text()
    out = format_source(src)
    assert format_source(out) == out
    if path.name in UNFORMATTED:
        return
    assert out == src, "run `rwc fmt stdlib examples`"
    if '"""' in src:
        return
    lines = []
    for ln in src.splitlines():
        body = ln.lstrip(" ")
        lines.append("\t" * ((len(ln) - len(body)) // 4) + body + "  ")
    tabs = format_source("\n".join(lines))
    # Aligned comments may move with the width of a tab.
    assert [ln.split("  #")[0].rstrip() for ln in tabs.splitlines()] == [
        ln.split("  #")[0].rstrip() for ln in src.splitlines()]


def test_no_spaces_at_all():
    """Without any optional space the program is the same."""
    src = (REPO / "examples" / "comprehension.rw").read_text()
    squeezed = src.replace(", ", ",").replace(" + ", "+").replace(" * ", "*").replace(" = ", "=").replace(": ", ":")
    kinds = [(t.kind, t.value) for t in tokenize(src)]
    assert [(t.kind, t.value) for t in tokenize(format_source(squeezed))] == [
        (k, v.replace(", ", ",").replace(": ", ":") if k.name in ("STRING", "FSTRING") else v) for k, v in kinds]


def _fmt(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "rwc.cli", "fmt", *args], cwd=REPO,
                          input=stdin, capture_output=True, text=True)


def test_cli(tmp_path):
    good = "def main() -> int:\n    return 0\n"
    (tmp_path / "sub").mkdir()
    a, b = tmp_path / "a.rw", tmp_path / "sub" / "b.rw"
    a.write_text(good)
    b.write_text("def main()->int:\n  return 0")

    r = _fmt("--check", str(tmp_path))
    assert r.returncode == 1
    assert "-def main()->int:\n" in r.stdout and "+def main() -> int:\n" in r.stdout
    assert str(a) not in r.stdout
    assert b.read_text() == "def main()->int:\n  return 0"

    r = _fmt(str(tmp_path))
    assert (r.returncode, r.stdout) == (0, f"formatted {b}\n")
    assert a.read_text() == b.read_text() == good
    assert _fmt("--check", str(tmp_path)).returncode == 0

    r = _fmt("-", stdin="x:int=1")
    assert (r.returncode, r.stdout) == (0, "x: int = 1\n")


def test_cli_leaves_a_broken_file_alone(tmp_path):
    bad, ugly = tmp_path / "bad.rw", tmp_path / "ugly.rw"
    bad.write_text("def main( -> int:\n  return 0\n")
    ugly.write_text("X:int=1\n")
    r = _fmt(str(bad), str(ugly))
    assert r.returncode == 1
    assert "bad.rw:1:" in r.stderr
    assert bad.read_text() == "def main( -> int:\n  return 0\n"
    assert ugly.read_text() == "X: int = 1\n"
