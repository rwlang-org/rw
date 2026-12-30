"""select over channel operations (specs 78 and 103)."""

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
HEAD = "def main() -> int:\n    a: Channel[int] = chan_new(0)\n    b: Channel[string] = chan_new(0)\n"


def _analyze(src: str):
    return analyze(desugar_module(parse(tokenize(src))))


def _main(body: str) -> str:
    return HEAD + body + "    return 0\n"


def _error(src: str) -> str:
    with pytest.raises(CompileError) as e:
        _analyze(src)
    return e.value.diagnostic.message


def test_bindings_are_options_of_the_element_type():
    src = _main(
        "    select:\n"
        "        case chan_recv(a) as x:\n"
        "            y: Option[int] = x\n"
        "            assert_eq(1, 1)\n"
        "        case chan_recv(b) as s:\n"
        "            t: Option[string] = s\n"
        "            assert_eq(1, 1)\n"
        "        case _:\n"
        "            print(\"idle\")\n"
    )
    _analyze(src)


def test_returns_when_every_arm_returns():
    src = (
        "def first(a: Channel[int], b: Channel[int]) -> int:\n"
        "    select:\n"
        "        case chan_recv(a):\n            return 1\n"
        "        case chan_recv(b):\n            return 2\n"
        "def main() -> int:\n    return 0\n"
    )
    _analyze(src)
    with pytest.raises(CompileError, match="does not return on all paths"):
        _analyze(src.replace("            return 2\n", "            print(2)\n"))


def test_select_is_still_a_plain_name():
    src = "def main() -> int:\n    select: int = 1\n    select = select + 1\n    print(select)\n    return 0\n"
    _analyze(src)


@pytest.mark.parametrize(("body", "message"), [
    ("    select:\n        case chan_recv(1) as x:\n            print(1)\n",
     "chan_recv in a select needs a Channel, found `int`"),
    ("    x = 1\n    select:\n        case chan_recv(a) as x:\n            print(1)\n",
     "variable `x` already declared"),
    ("    select:\n        case chan_send(1, 2):\n            print(1)\n",
     "chan_send in a select needs a Channel, found `int`"),
    ("    select:\n        case chan_send(a, \"x\"):\n            print(1)\n",
     "chan_send argument 2 must be int, found `string`"),
    ("    select:\n        case chan_recv(a):\n            print(1)\n        case timeout(1.5):\n            print(2)\n",
     "a select timeout must be int milliseconds, found `float`"),
])
def test_errors(body, message):
    assert _error(_main(body)) == message


@pytest.mark.parametrize(("body", "message"), [
    ("    select:\n        case _:\n            print(1)\n",
     "a select needs at least one `chan_recv` or `chan_send` case"),
    ("    select:\n        case _:\n            print(1)\n        case chan_recv(a):\n            print(2)\n",
     "`case _:` must be the last arm of a select"),
    ("    select:\n        case chan_close(a):\n            print(1)\n",
     "a select case must be `chan_recv(ch) as name`, `chan_send(ch, v)`, `timeout(ms)` or `_`"),
    ("    select:\n        case timeout(1):\n            print(1)\n",
     "a select needs at least one `chan_recv` or `chan_send` case"),
    ("    select:\n        case timeout(1):\n            print(1)\n        case chan_recv(a):\n            print(1)\n"
     "        case timeout(2):\n            print(1)\n",
     "a select has at most one `timeout` case"),
    ("    select:\n        case timeout(1):\n            print(1)\n        case chan_recv(a):\n            print(1)\n"
     "        case _:\n            print(1)\n",
     "a select with `case _:` never waits, so it cannot have a `timeout` case"),
])
def test_parse_errors(body, message):
    with pytest.raises(ParserError, match=message.replace("(", r"\(").replace(")", r"\)")):
        parse(tokenize(_main(body)))


def _run(src: Path, out: Path, opt: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("opt", ["0", "2"])
def test_send_example(tmp_path, opt):
    src = REPO / "examples" / "select_send.rw"
    run = _run(src, tmp_path / "a", opt)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


def test_operands_are_evaluated_in_order_and_an_unsent_value_stays(tmp_path):
    src = tmp_path / "a.rw"
    src.write_text(
        "def say(s: string, n: int) -> int:\n    print(s)\n    return n\n\n"
        "def pick(ch: Channel[int], s: string) -> Channel[int]:\n    print(s)\n    return ch\n\n"
        "def main() -> int:\n"
        "    a: Channel[int] = chan_new(1)\n    b: Channel[int] = chan_new(1)\n"
        "    chan_send(a, 1)\n"
        "    select:\n"
        "        case chan_send(pick(a, \"a\"), say(\"value\", 2)):\n            print(\"sent\")\n"
        "        case timeout(say(\"ms\", 1)):\n            print(\"timeout\")\n"
        "        case chan_recv(pick(b, \"b\")):\n            print(\"received\")\n"
        "    print(len(a))\n    return 0\n")
    run = _run(src, tmp_path / "a", "2")
    assert run.stdout.splitlines() == ["a", "value", "ms", "b", "timeout", "1"]


@pytest.mark.parametrize("close", ["    chan_close(ch)\n", "    spawn close_later(ch)\n"])
def test_send_on_a_closed_channel_aborts(tmp_path, close):
    """Closed before the select, and while it waits."""
    src = tmp_path / "a.rw"
    src.write_text(
        "def close_later(ch: Channel[int]) -> void:\n    sleep(20)\n    chan_close(ch)\n\n"
        "def main() -> int:\n    ch: Channel[int] = chan_new(0)\n" + close +
        "    select:\n        case chan_send(ch, 1):\n            print(1)\n"
        "        case timeout(5000):\n            print(2)\n    return 0\n")
    run = _run(src, tmp_path / "a", "2")
    assert run.returncode != 0 and run.stdout == ""
    assert "send on a closed channel" in run.stderr
