"""panic, `-> Never` and `while true:` in the return check (spec 95)."""

from __future__ import annotations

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
MAIN = "\ndef main() -> int:\n    return 0\n"


def _check(src: str) -> None:
    analyze(desugar_module(parse(tokenize(src + MAIN))))


@pytest.mark.parametrize("src", [
    'def f() -> int:\n    panic("x")\n',
    "def f() -> int:\n    os_exit(1)\n",
    "def f(b: bool) -> int:\n    if b:\n        return 1\n    else:\n        panic(\"x\")\n",
    "def f() -> int:\n    while true:\n        sleep(1)\n",
    # `break` of an inner loop, and `continue`, do not leave the outer one
    "def f() -> int:\n    while true:\n        for x in [1]:\n            break\n        continue\n",
    "def f() -> int:\n    while true:\n        while x_less(1):\n            break\n"
    "def x_less(n: int) -> bool:\n    return n < 1\n",
    # a function declared after its use, a method, and a loop as the end
    'def f() -> int:\n    die()\ndef die() -> Never:\n    panic("x")\n',
    'class C:\n    x: int\n    def die(self) -> Never:\n        os_exit(self.x)\ndef f(c: C) -> int:\n    c.die()\n'
    "def g() -> int:\n    C(1).die()\n",
    "def f() -> Never:\n    while true:\n        sleep(1)\n",
    "def f() -> int:\n    m = mutex_new()\n    with m:\n        while true:\n            sleep(1)\n",
    'extern "c" def abort() -> Never\ndef f() -> int:\n    abort()\n',
    # a function or type of the program comes first
    "def panic(n: int) -> int:\n    return n\ndef f() -> int:\n    return panic(1)\n",
    "class Never:\n    x: int\ndef f() -> Never:\n    return Never(1)\n",
])
def test_accepted(src):
    _check(src)


NO_RETURN = "function `f` does not return on all paths"
ONLY_RETURN_TYPE = "`Never` can only be the return type of a top-level function or a method"


@pytest.mark.parametrize("src, msg", [
    ("def f() -> int:\n    while true:\n        break\n", NO_RETURN),
    ("def f() -> int:\n    while true:\n        with mutex_new():\n            if 1 < 2:\n                break\n",
     NO_RETURN),
    ("def f() -> int:\n    while 1 < 2:\n        sleep(1)\n", NO_RETURN),
    ("def f() -> int:\n    while false:\n        sleep(1)\n", NO_RETURN),
    ("def f(b: bool) -> int:\n    if b:\n        panic(\"x\")\n", NO_RETURN),
    ('def f() -> int:\n    defer panic("x")\n', NO_RETURN),
    ("def panic(s: string) -> void:\n    print(s)\ndef f() -> int:\n    panic(\"x\")\n", NO_RETURN),
    ("def f(os_exit: Callable[[int], void]) -> int:\n    os_exit(1)\n", NO_RETURN),
    ("def f() -> Never:\n    print(1)\n", "function `f` is declared `-> Never` but can reach its end"),
    ("def f() -> Never:\n    return\n", "a function declared `-> Never` cannot return"),
    ("def f() -> int:\n    x = panic(\"x\")\n", "cannot assign a void value to `x`"),
    ("def f() -> int:\n    panic(1)\n", "panic argument 1 must be string, found `int`"),
    ("def f(x: Never) -> int:\n    return 1\n", ONLY_RETURN_TYPE),
    ("def f() -> Option[Never]:\n    return None\n", ONLY_RETURN_TYPE),
    ("def f() -> int:\n    def g() -> Never:\n        os_exit(1)\n    g()\n", ONLY_RETURN_TYPE),
])
def test_rejected(src, msg):
    with pytest.raises(CompileError) as e:
        _check(src)
    assert e.value.diagnostic.message == msg


def _build_run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "never.rw"
    run = _build_run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_panic_message_and_status(tmp_path, opt):
    src = tmp_path / "a.rw"
    src.write_text(
        "def die(n: int) -> Never:\n"
        '    defer print("not run")\n'
        '    panic(f"bad {n}")\n'
        "\n"
        "def f(n: int) -> int:\n"
        "    while true:\n"
        "        if n == 1:\n"
        "            die(n)\n"
        "        return n\n"
        "\n"
        "def main() -> int:\n"
        "    print(f(2))\n"
        "    print(await spawn f(1))\n"
        "    return 0\n")
    run = _build_run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stdout, run.stderr) == (1, "2\n", "rw: panic in die (line 3): bad 1\n")
