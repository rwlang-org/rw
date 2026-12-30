"""if case / while case, unwrap, expect, unwrap_or and map_err (spec 96)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from rwc.desugar import desugar_module
from rwc.diagnostics import CompileError
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.sema import analyze

REPO = Path(__file__).resolve().parent.parent
NUM = (
    "def num(s: string) -> Result[int, string]:\n"
    "    match str_to_int(s):\n"
    "        case Some(n):\n"
    "            return Ok(n)\n"
    "        case None:\n"
    '            return Err("bad " + s)\n'
    "\n"
)


def _main(body: str) -> str:
    return NUM + "def main() -> int:\n" + body + "    return 0\n"


@pytest.mark.parametrize("src, msg", [
    (_main("    if case x = 1:\n        print(x)\n"), "the pattern of this `if case` always matches"),
    (_main("    while case (a, _) = (1, 2):\n        print(a)\n"),
     "the pattern of this `while case` always matches"),
    (_main("    if case Some(x):\n        print(x)\n"), "expected '=' after the pattern, got COLON (':')"),
    (_main("    if case Ok(x) = Some(1):\n        print(x)\n"), "pattern `Ok(...)` cannot match a `Option[int]`"),
    (_main("    if case Some(x) = Some(1):\n        print(x)\n    print(x)\n"), "undefined variable: x"),
    (_main("    print(unwrap(1))\n"), "unwrap argument 1 must be an Option or a Result, found `int`"),
    (_main("    print(unwrap())\n"), "unwrap takes 1 argument, got 0"),
    (_main("    print(expect(Some(1)))\n"), "expect takes 2 arguments, got 1"),
    (_main("    print(expect(Some(1), 2))\n"), "expect argument 2 must be string, found `int`"),
    (_main('    print(unwrap_or(Some(1), "a"))\n'), "unwrap_or argument 2 must be int, found `string`"),
    (_main("    print(map_err(Some(1), lambda e: e))\n"), "map_err argument 1 must be a Result, found `Option[int]`"),
    (_main('    print(map_err(num("z"), lambda e: print(e)))\n'),
     "map_err argument 2 must be a function that takes `string` and returns a value, "
     "found `Callable[[string], void]`"),
    ("def f(o: Option[int]) -> int:\n    while case Some(x) = o:\n        return x\n" + _main(""),
     "function `f` does not return on all paths"),
    ("def f(o: Option[int]) -> int:\n    if case Some(x) = o:\n        return x\n" + _main(""),
     "function `f` does not return on all paths"),
])
def test_errors(src, msg):
    with pytest.raises((CompileError, ParserError)) as e:
        analyze(desugar_module(parse(tokenize(src))))
    assert (e.value.diagnostic.message if isinstance(e.value, CompileError) else e.value.message) == msg


def test_functions_with_these_names_come_first():
    src = ("def expect(n: int) -> int:\n    return n\n\ndef unwrap(s: string) -> string:\n    return s\n\n"
           + _main('    print(expect(1))\n    print(unwrap("a"))\n'))
    analyze(desugar_module(parse(tokenize(src))))


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "unwrap.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("body, message", [
    ("    o: Option[int] = None\n    print(unwrap(o))\n", "unwrap of None"),
    ('    o = num("z")\n    print(unwrap(o))\n', "unwrap of Err: bad z"),
    ('    o: Option[int] = None\n    print(expect(o, "no number"))\n', "no number"),
    ('    o = num("z")\n    print(expect(o, "no number"))\n', "no number: bad z"),
    # an error without text
    ('    o: Result[int, Mutex] = Err(mutex_new())\n    print(expect(o, "locked"))\n', "locked"),
])
def test_panics(tmp_path, body, message):
    src = tmp_path / "a.rw"
    src.write_text(_main(body))
    run = _run(src, tmp_path / "a", "2")
    assert (run.returncode, run.stdout, run.stderr) == (1, "", f"rw: panic in main (line 10): {message}\n")


@pytest.mark.parametrize("opt", ["0", "2"])
def test_values(tmp_path, opt):
    src = tmp_path / "a.rw"
    src.write_text(
        "def shout(s: string) -> string:\n    return str_upper(s)\n\n"
        "def drain(ch: Channel[int]) -> int:\n"
        "    while true:\n"
        "        while case Some(x) = chan_recv(ch):\n"
        "            if x == 2:\n"
        "                break\n"
        "            print(x)\n"
        "        return 9\n\n"
        + _main(
            "    small: Option[u8] = None\n"
            "    b: u8 = unwrap_or(small, 200)\n"
            "    print(b)\n"
            "    names: Option[List[string]] = None\n"
            "    print(unwrap_or(names, []))\n"
            "    k = 3\n"
            '    print(map_err(num("z"), lambda e: len(e) + k))\n'
            '    print(map_err(num("z"), lambda e: map_err(num(e), lambda g: g + "!")))\n'
            '    print(map_err(num("5"), lambda e: Some(e)))\n'
            '    print(map_err(num("z"), shout))\n'
            "    ch: Channel[int] = chan_new(4)\n"
            "    chan_send(ch, 1)\n"
            "    chan_send(ch, 2)\n"
            "    print(drain(ch))\n"))
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout.splitlines() == [
        "200", "[]", "Err(8)", 'Err(Err("bad bad z!"))', "Ok(5)", 'Err("BAD Z")', "1", "9"]
