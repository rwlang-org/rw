"""Reporting several type errors at once (spec 84)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import MAX_ERRORS, CompileError
from rwc.lexer import tokenize
from rwc.parser import parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent


def errors(src: str) -> list[tuple[int, str]]:
    with pytest.raises(CompileError) as ei:
        analyze(desugar_module(parse(tokenize(src))), filename="t.rw")
    assert ei.value.diagnostic is ei.value.diagnostics[0]
    return [(d.line, d.message) for d in ei.value.diagnostics]


MAIN = "def main() -> int:\n    return 0\n"


def test_independent_errors_in_statements_and_functions():
    got = errors("""def f(a: int) -> int:
    print(nope)
    b: int = "s"
    return b + 1

def g() -> string:
    return 5

def main() -> int:
    return "x"
""")
    assert got == [
        (2, "undefined variable: nope"),
        (3, "type mismatch: declared `int`, value has type `string`"),
        (7, "return type mismatch: expected `string`, found `int`"),
        (10, "return type mismatch: expected `int`, found `string`"),
    ]


@pytest.mark.parametrize("body", [
    # Everything after the first line only follows from `x` being broken.
    "    x = nope()\n    print(x + 1)\n    y = x\n    y = 3\n    print(y.z)\n",
    "    x = nope()\n    if x:\n        print(x)\n    for i in x:\n        print(i + 1)\n",
    "    x, z = nope()\n    print(x + z)\n    w = [x]\n    print(w[0] + 1)\n",
    "    x = nope()\n    f = lambda: x\n    print(len(x))\n    x.go()\n",
])
def test_no_follow_up_errors(body):
    got = errors("def main() -> int:\n" + body + "    return 0\n")
    assert got == [(2, "undefined function: nope")]


def test_a_failed_return_is_not_also_a_missing_return():
    assert errors("def f() -> int:\n    return nope\n\n" + MAIN) == [(2, "undefined variable: nope")]


def test_declared_type_is_kept_after_a_bad_initializer():
    got = errors("def main() -> int:\n    n: int = nope\n    s: string = n\n    return n\n")
    assert got == [
        (2, "undefined variable: nope"),
        (3, "type mismatch: declared `string`, value has type `int`"),
    ]


def test_blocks_are_checked_after_a_bad_header():
    got = errors("""def main() -> int:
    if nope1:
        print(a1)
    else:
        print(a2)
    while nope2:
        print(a3)
        break
    for i in nope3:
        print(a4)
        continue
    match nope4:
        case Some(v):
            print(v + 1)
            print(a5)
        case None:
            print(a6)
    return 0
""")
    assert [m.split(": ")[1] for _, m in got] == [
        "nope1", "a1", "a2", "nope2", "a3", "nope3", "a4", "nope4", "a5", "a6",
    ]


def test_declaration_phases():
    # Signature errors are reported together; the bodies are not checked.
    got = errors("def f(a: Foo) -> int:\n    return nope\n\ndef g(a: int, a: int) -> Bar:\n    return 0\n\n" + MAIN)
    assert [line for line, _ in got] == [1, 4]
    assert "duplicate parameter: a" in got[1][1]
    # A broken alias does not make its users errors too.
    got = errors("type A = Foo\ntype B = List[A]\ntype C = Bar\n\n" + MAIN)
    assert [line for line, _ in got] == [1, 3]


def test_missing_main_does_not_hide_body_errors():
    got = errors("def f() -> int:\n    return nope\n")
    assert [m for _, m in got] == ["every rw program must define `def main() -> int`", "undefined variable: nope"]


def test_limit():
    def program(n: int) -> str:
        return "def main() -> int:\n" + "    print(nope)\n" * n + "    return 0\n"
    for n, truncated in ((MAX_ERRORS, False), (MAX_ERRORS + 1, True)):
        with pytest.raises(CompileError) as ei:
            analyze(desugar_module(parse(tokenize(program(n)))), filename="t.rw")
        assert (len(ei.value.diagnostics), ei.value.truncated) == (MAX_ERRORS, truncated)


def _check(path: Path) -> str:
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "check", str(path)],
                       capture_output=True, text=True, cwd=REPO, timeout=60)
    assert r.returncode == 1
    return r.stderr


def test_cli_output(tmp_path):
    # Each snippet comes from the file its error is in.
    (tmp_path / "lib.rw").write_text("def helper() -> int:\n    return lib_bad\n")
    p = tmp_path / "p.rw"
    p.write_text("import lib\n\ndef main() -> int:\n    print(root_bad)\n    return lib.helper()\n")
    out = _check(p)
    assert "  4  |     print(root_bad)" in out and "  2  |     return lib_bad" in out
    assert out.endswith("2 errors\n")

    p.write_text("def main() -> int:\n    return bad\n")
    assert "errors" not in _check(p)
    p.write_text("def main() -> int:\n" + "    print(bad)\n" * 30 + "    return 0\n")
    assert _check(p).endswith(f"too many errors; stopped after {MAX_ERRORS}\n")
