"""`rwc lint` (spec 119)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.cli import main
from rwc.driver import check_source
from rwc.lint import RULES, lint

REPO = Path(__file__).resolve().parent.parent
MAIN = "def main() -> int:\n    return 0\n"


def _lint(tmp_path, source, name="t.rw"):
    """(rule, line, message) of each finding. The source must compile."""
    path = tmp_path / name
    path.write_text(source)
    check_source(source, str(path))
    return [(d.code, d.line, d.message) for d in lint(path)]


def _lines(tmp_path, source, rule):
    found = _lint(tmp_path, source)
    assert {code for code, _, _ in found} <= {rule}
    return [line for _, line, _ in found]


def test_unused_import(tmp_path):
    source = ("import fs\nimport path as p\nimport json\nfrom path import join, basename as base\n"
              "from json import Value as J, parse\n"
              "def main() -> int:\n    print(join(\"a\", \"b\"))\n    x: Option[J] = None\n    f = json.parse\n"
              "    print(f\"{p.join(\"a\", \"b\")} {x == None}\")\n    f(\"1\")\n    return 0\n")
    assert _lint(tmp_path, source) == [
        ("unused-import", 1, "`fs` is imported but not used"),
        ("unused-import", 4, "`base` is imported but not used"),
        ("unused-import", 5, "`parse` is imported but not used"),
    ]


def test_unused_function(tmp_path):
    helpers = ("def a() -> int:\n    return b()\ndef b() -> int:\n    return a()\ndef c() -> int:\n    return d()\n"
               "def d() -> int:\n    return 1\ndef _e() -> int:\n    return 1\n"
               "def m() -> int:\n    return 1\nclass C:\n    x: int\n    def f(self) -> int:\n        return m()\n")
    used = "def main() -> int:\n    g = c\n    return g()\n"
    found = [(n, f"function `{f}` is never used") for n, f in [(1, "a"), (3, "b")]]
    assert [d[1:] for d in _lint(tmp_path, helpers + used)] == found
    # A library: without `pub`, others can use everything.
    (tmp_path / "lib.rw").write_text(helpers)
    assert lint(tmp_path / "lib.rw") == []
    (tmp_path / "lib.rw").write_text(helpers + "pub def z() -> int:\n    return c()\n")
    assert [d.line for d in lint(tmp_path / "lib.rw")] == [1, 3]
    # The tests are the roots of a test file.
    (tmp_path / "test_x.rw").write_text(helpers + "def test_c() -> void:\n    assert_eq(c(), 1)\n")
    assert [d.line for d in lint(tmp_path / "test_x.rw")] == [1, 3]


def test_directory_module(tmp_path):
    geo = tmp_path / "geo"
    geo.mkdir()
    (geo / "a.rw").write_text("import path\nimport fs\npub def f() -> int:\n    return g()\n")
    (geo / "b.rw").write_text("def g() -> int:\n    print(path.join(\"a\", \"b\"))\n    return 1\n\n"
                              "def h() -> int:\n    return 1\n")
    assert [(Path(d.file).name, d.line, d.code) for d in lint(geo)] == [
        ("a.rw", 2, "unused-import"), ("b.rw", 5, "unused-function")]


@pytest.mark.parametrize("body, lines", [
    ("return 1\nprint(1)\nprint(2)", [3]),
    ("if n > 0:\n    return 1\nelse:\n    panic(\"x\")\nreturn 2", [6]),
    ("if n > 0:\n    return 1\nreturn 2", []),
    ("while true:\n    sleep(1)\nreturn 1", [4]),
    ("while true:\n    if n > 1:\n        break\nreturn 1", []),
    ("while true:\n    for i in range(3):\n        break\nreturn 1", [5]),
    ("for i in range(3):\n    continue\n    print(i)\nreturn 1", [4]),
    ("fail()\nreturn 1", [3]),
    ("match Some(n):\n    case Some(x):\n        return x\n    case None:\n        return 0\nreturn 1", [7]),
    ("match n:\n    case 1:\n        return 1\n    case _:\n        return 0\nreturn 1", [7]),
    ("match n:\n    case 1:\n        return 1\n    case 2:\n        return 0\n    case _:\n        pass\nreturn 1", []),
    ("while case Some(x) = Some(n):\n    print(x)\nreturn 1", []),
    ("f = lambda: 1\ndef g() -> int:\n    return f()\n    print(1)\nreturn g()", [5]),
])
def test_unreachable_code(tmp_path, body, lines):
    source = "def f(n: int) -> int:\n" + "".join(f"    {line}\n" for line in body.split("\n"))
    source += "def fail() -> Never:\n    panic(\"no\")\ndef main() -> int:\n    return f(1)\n"
    if "fail()" not in body:
        source = source.replace("def fail", "def _fail")
    if "f = lambda" in body:
        source = source.replace("f = lambda", "k: Callable[[], int] = lambda").replace("return f()\n", "return k()\n")
    assert _lines(tmp_path, source, "unreachable-code") == lines


def test_shadowed_name(tmp_path):
    source = '''import path
from fs import exists
K: int = 1
enum E:
    A(int)
    B
def f(path: string) -> int:
    f = 1
    f = 2
    for K in range(3):
        print(K)
    match E.A(1):
        case E.A(exists):
            print(exists)
        case E.B:
            pass
    _main = 1
    return f + len(path)
def main() -> int:
    n = 1
    def g(n: int) -> int:
        m = n
        return m
    h: Callable[[int], int] = lambda n: n
    m = 2
    print(path.join("a", "b"), )
    print(exists("a"))
    print(K)
    return f("") + g(1) + h(1) + m + n
'''
    found = _lint(tmp_path, source)
    assert found == [("shadowed-name", line, f"`{name}` shadows {what}") for line, name, what in [
        (7, "path", "the import `path`"), (8, "f", "the function `f`"), (10, "K", "the constant `K`"),
        (13, "exists", "the import `exists`"), (21, "n", "a local of the enclosing function"),
        (22, "m", "a local of the enclosing function"), (24, "n", "a local of the enclosing function")]]


def test_reassigned_variable(tmp_path):
    source = '''def f(a: int, b: int, c: int, d: int) -> int:
    a = 1
    b = b + 1
    c += 1
    if a > 1:
        d = 1
    for i in range(3):
        i += 1
        for x, y in [(1, 2)]:
            x = i
            i, z = (1, y)
            print(x + z)
        x = 1
        print(x)
    i = 5
    return a + b + c + d + i
def main() -> int:
    return f(1, 2, 3, 4)
'''
    assert _lines(tmp_path, source, "reassigned-variable") == [2, 8, 10, 11]


def _cli(capsys, *args):
    status = main(["lint", *map(str, args)])
    out = capsys.readouterr()
    return status, out.out, out.err


def test_command(tmp_path, capsys):
    bad = tmp_path / "bad.rw"
    bad.write_text("import fs\ndef main() -> int:\n    x = 1\n    return 0\n")
    status, _, err = _cli(capsys, bad)
    assert status == 1 and err.endswith("2 warnings\n")
    assert "warning[unused-variable]" in err and "warning[unused-import]" in err
    status, _, err = _cli(capsys, bad, "-W", "no-unused-import")
    assert status == 1 and err.endswith("1 warning\n") and "unused-import" not in err
    assert _cli(capsys, bad, "-W", "no-unused-import", "-W", "no-unused-variable") == (0, "", "")
    (tmp_path / "broken.rw").write_text("def main() -> int:\n    return x\n")
    status, _, err = _cli(capsys, tmp_path)
    assert status == 1 and "undefined variable" in err and "2 warnings" in err
    (tmp_path / "good.rw").write_text(MAIN)
    assert _cli(capsys, tmp_path / "good.rw") == (0, "", "")
    assert _cli(capsys)[0] == 2


def test_warnings_of_imports_are_left_out(tmp_path, capsys):
    (tmp_path / "lib.rw").write_text("def f() -> int:\n    x = 1\n    return 0\n")
    (tmp_path / "main.rw").write_text("import lib\ndef main() -> int:\n    return lib.f()\n")
    assert _cli(capsys, tmp_path / "main.rw") == (0, "", "")
    assert _cli(capsys, tmp_path)[2].endswith("1 warning\n")


def test_rules_option_and_unknown_rule(capsys):
    _, out, _ = _cli(capsys, "--rules")
    assert [line.split()[0] for line in out.splitlines()] == ["unused-variable", "non-exhaustive-match", *RULES]
    with pytest.raises(SystemExit):
        _cli(capsys, "x.rw", "-W", "no-such")


def test_build_does_not_know_lint_rules(tmp_path):
    (tmp_path / "a.rw").write_text(MAIN)
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "check", "-W", "no-unused-import", str(tmp_path / "a.rw")],
                       capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 2 and "unknown warning `unused-import`" in r.stderr
