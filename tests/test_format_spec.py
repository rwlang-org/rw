"""Format specs in f-strings (spec 92)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import LexerError, tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent
FORM = "it has the form `[[fill]align][+][0][width][.precision][type]`"


def _error(expr: str) -> tuple[str, int]:
    src = f"def main() -> int:\n    n = 1\n    x = 1.5\n    s = \"a\"\n    m = mutex_new()\n    print(f\"{expr}\")\n    return 0\n"
    with pytest.raises((CompileError, ParserError, LexerError)) as e:
        analyze(desugar_module(parse(tokenize(src))))
    d = e.value.diagnostic if isinstance(e.value, CompileError) else e.value
    return d.message, d.col


@pytest.mark.parametrize("expr, msg", [
    ("{n:}", f"invalid format spec ``; {FORM}"),
    ("{n:5q}", f"invalid format spec `5q`; {FORM}"),
    ("{n: 5}", f"invalid format spec ` 5`; {FORM}"),
    ("{n:{n}}", "a format spec cannot contain `{`"),
    ("{n:<05}", "`0` cannot be combined with an alignment; use `0` as the fill character"),
    ("{n:1001}", "the width of a format spec is at most 1000"),
    ("{x:.101f}", "the precision of a format spec is at most 100"),
    ("{x:d}", "format type `d` does not apply to `float`"),
    ("{x:x}", "format type `x` does not apply to `float`"),
    ("{x:.2}", "a precision needs format type `f` or `e`"),
    ("{n:f}", "format type `f` does not apply to `int`"),
    ("{n:.2}", "a precision does not apply to `int`"),
    ("{s:.2}", "a precision does not apply to `string`"),
    ("{s:05}", "`0` in a format spec does not apply to `string`"),
    ("{true:+}", "`+` in a format spec does not apply to `bool`"),
    ("{[1]:x}", "format type `x` does not apply to `List[int]`"),
    ("{m:5}", "cannot format `Mutex`"),
])
def test_errors(expr, msg):
    got, col = _error(expr)
    assert got == msg
    assert col == len("    print(f\"{") + expr.rindex(":" if "{n}" not in expr else ":{") + 1


def test_unterminated():
    assert _error("{n:5")[0] == "unterminated '{' in f-string"


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "format_spec.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


def test_same_as_python(tmp_path):
    """Where a spec exists in Python too, the text is the same."""
    ints = [0, 7, -7, 255, 2**63 - 1, -(2**63) + 1]
    floats = [0.0, 1.5, -2.675, 1e300, 1e-7, -0.04]
    int_specs = ["d", "x", "X", "o", "b", "+", "+d", "08", "+08x", "5", "<9", "^9", "*>9d", "0<9", "}>4"]
    float_specs = [".2f", "f", "e", ".0f", ".3e", "+.1f", "012.3f", ">14.2f", "_^14.1e", "+012.1f"]
    cases = [(v, s) for v in ints for s in int_specs if "}" not in s] + [(v, s) for v in floats for s in float_specs]
    body = "".join(f"    v{i} = {v!r}\n    print(f\"[{{v{i}:{s}}}]\")\n" for i, (v, s) in enumerate(cases))
    src = tmp_path / "main.rw"
    src.write_text("def main() -> int:\n" + body
                   + "    inf = 1e300 * 1e300\n    print(f\"[{inf:06.1f}] [{-inf:<6.1f}]\")\n    return 0\n")
    run = _run(src, tmp_path / "a", "2")
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout.splitlines() == [f"[{format(v, s)}]" for v, s in cases] + ["[   inf] [-inf  ]"]
