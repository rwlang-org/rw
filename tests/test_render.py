"""Labels, notes, and colors in diagnostics (spec 118)."""

from __future__ import annotations

import io

import pytest

from rwc.diagnostics import CompileError, Diagnostic, DiagnosticRenderer, Label, use_color
from rwc.driver import check_source


def _labels(source: str) -> list[tuple[int, int, str]]:
    with pytest.raises(CompileError) as e:
        check_source(source, "t.rw")
    d, = e.value.diagnostics
    return [(b.line, b.col, b.text) for b in d.labels]


def test_layout():
    d = Diagnostic("a.rw", 4, 5, 2, "wrong", help="fix it", notes=["one", "two"], labels=[
        Label("a.rw", 1, 1, 3, "first"), Label("a.rw", 4, 1, 1, "same line"), Label("b.rw", 1200, 2, 1, "elsewhere"),
        Label("a.rw", 5, 1, 1, "next")])
    assert DiagnosticRenderer({"a.rw": "abc\n\n\nd = efg\nh\n", "b.rw": "\n" * 1199 + "xyz"}).render(d) == """\
error: wrong
     --> a.rw:4:5
      |
   1  | abc
      | --- first
    ...
   4  | d = efg
      |     ^^
      | - same line
   5  | h
      | - next
     ::: b.rw:1200:2
      |
1200  | xyz
      |  - elsewhere
      = note: one
      = note: two
      = help: fix it"""


@pytest.mark.parametrize("line, col, length, marks", [
    ('x = "日本" + 1', 12, 1, "             ^"),
    ('x = "日本" + 1', 5, 4, "    ^^^^^^"),
    ("\ta\tbc", 4, 2, "\t \t^^"),
    ("e\u0301 = 1", 6, 1, "    ^"),
    ("abc", 2, 10, " ^^"),       # a span ends with its line
    ("abc", 4, 1, "   ^"),
])
def test_columns(line, col, length, marks):
    out = Diagnostic("a.rw", 1, col, length, "m").render(line)
    assert out.splitlines()[4] == "     | " + marks


def test_missing_source():
    out = DiagnosticRenderer().render(Diagnostic("no/such.rw", 3, 1, 1, "m"))
    assert out.splitlines()[3] == "  3  | "


def test_color(monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert use_color(Terminal()) and not use_color(io.StringIO())
    monkeypatch.setenv("TERM", "dumb")
    assert not use_color(Terminal())
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NO_COLOR", "1")
    assert not use_color(Terminal())

    d = Diagnostic("a.rw", 1, 1, 1, "m", "warning", code="rule")
    out = DiagnosticRenderer({"a.rw": "x"}, color=True).render(d)
    assert out.startswith("\033[1;33mwarning[rule]\033[0m\033[1m: m\033[0m\n")
    assert "\033[1;33m^\033[0m" in out


F = "def f(a: int) -> int:\n"


@pytest.mark.parametrize("source, want", [
    (F + "    return 1\n" + F + "    return 2\n", (1, 1, "also defined here")),
    ("class A:\n    x: int\nclass A:\n    y: int\n", (1, 1, "also defined here")),
    ("class A:\n    x: int\nenum A:\n    B\n", (1, 1, "also defined here")),
    ("class A:\n    x: int\ntrait A:\n    def g(self) -> int\n", (1, 1, "also defined here")),
    ("type A = int\ntype A = string\n", (1, 1, "also defined here")),
    ("class A:\n    x: int\ndef A() -> int:\n    return 1\n", (1, 1, "also defined here")),
    ("A: int = 1\nA: int = 2\n", (1, 1, "also defined here")),
    (F + '    a = ""\n    return a\n', (1, 7, "declared here")),
    (F + '    b = 1\n    b = ""\n    return a\n', (2, 5, "declared here")),
    (F + "    b: int = 1\n    b: int = 2\n    return b\n", (2, 5, "declared here")),
    (F + '    b = 1\n    b, c = ("", 1)\n    return c\n', (2, 5, "declared here")),
    (F + '    return ""\n', (1, 18, "the return type is declared here")),
    (F + '    return f("")\n', (1, 7, "`a` is declared here")),
    (F + "    return f(1, 2)\n", (1, 1, "defined here")),
])
def test_labels(source, want):
    assert _labels(source) == [want]


def test_no_label_when_the_place_is_not_known():
    assert _labels('def f(o: Option[int]) -> int:\n    match o:\n        case Some(x):\n            x = ""\n'
                   "        case None:\n            pass\n    return 1\n") == []
    # The closure's `return`, not the one of `f`.
    assert _labels(F + '    def g(b: int) -> int:\n        return ""\n    return g(1)\n') == []


def test_where_an_instance_was_needed():
    with pytest.raises(CompileError) as e:
        check_source("def f[T](x: T) -> int:\n    return f([x])\ndef g() -> int:\n    return f(1)\n", "t.rw")
    note, = e.value.diagnostic.notes
    assert note.startswith("in `f[List[") and note.endswith("needed at t.rw:2") and len(note) < 120
