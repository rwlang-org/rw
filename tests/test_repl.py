"""`rwc repl` (spec 124)."""

from __future__ import annotations

import os
import pty
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rwc import types as T
from rwc.repl import Repl, _cells_of_file, is_complete

COMMAND = [sys.executable, "-m", "rwc.cli", "repl"]
ROOT = Path(__file__).resolve().parent.parent


def session(text: str, cwd: Path | None = None) -> tuple[list[str], str, int]:
    """The lines of stdout, stderr, and the exit status."""
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    r = subprocess.run(COMMAND, input=text, capture_output=True, text=True, timeout=120, cwd=cwd, env=env)
    return r.stdout.splitlines(), r.stderr, r.returncode


def test_values_variables_and_definitions():
    out, err, code = session('''\
1 + 2
x = 5
x = x * 2
x
name: string = "r\\nw"
name
None == Some(1)
xs: List[int] = [1, 2]
def double(n: int) -> int:

    return n * 2
[double(v) for v in xs]
class P:
    a: int
    b: string
p = P(1, "z")
p.a = 7
p
a, b = 1.5, b"q"
b
double
LIMIT: int = 3
def over(n: int) -> bool:
    return n > LIMIT
over(4)
for i in range(2):
    print(i)
if x == 10:
    print("ten")
else:
    print("other")
print("plain")
''')
    assert err == ""
    assert out == ["3", "10", '"r\\nw"', "false", "[2, 4]", 'P(a=7, b="z")', 'b"q"',
                   "<Callable[[int], int]>", "true", "0", "1", "ten", "plain"]
    assert code == 0


def test_redefinition():
    out, err, code = session('''\
def f(n: int) -> int:
    return n + 1
def g(n: int) -> int:
    return f(n) * 2
g(1)
def f(n: int) -> int:
    return n + 10
g(1)
def f(s: string) -> string:
    return s + "!"
f("a")
class P:
    a: int
p = P(3)
ps = [p]
n = 1
class P:
    a: int
p
class P:
    a: string
:vars
n: string = "now text"
n
enum E:
    A
    B(int)
trait Name:
    def name(self) -> string
impl Name for E:
    def name(self) -> string:
        return "one"
impl Name for E:
    def name(self) -> string:
        return "two"
E.B(3).name()
''')
    assert out == ["4", "22", '"a!"', "P(a=3)", "n: int", '"now text"', '"two"']
    assert [line for line in err.splitlines()] == [
        "note: removed `g`, which does not compile any more: argument 1 of `f`: expected `string`, found `int`",
        "note: removed the variable `p`: its type `P` is not the same any more",
        "note: removed the variable `ps`: its type `List[P]` is not the same any more",
    ]
    assert code == 0


def test_errors_change_nothing():
    out, err, code = session('''\
x = 1
x = "text"
x + y
def f() -> int:
    return zz
f()
x
return 1
''')
    assert out == ["1"]
    assert "undefined variable: y\n    --> <input 2>:1:5" in err
    assert "undefined variable: zz\n    --> <input 2>:2:12" in err
    assert "undefined function: f" in err
    assert "`return` is only possible in a function" in err
    assert code == 1


def test_a_panic_keeps_the_variables():
    out, err, code = session('''\
x = 1
xs = [1, 2]
def check(n: int) -> int:
    assert n > 0, "too small"
    return n
if x == 1:
    x = 2
    x = check(0)
x
xs[5]
1 / (x - 1)
c: Channel[int] = chan_new(1)
chan_close(c)
chan_send(c, 1)
chan_send(c, 1)
x
''')
    assert out == ["1", "1"]
    assert "too small" in err
    assert "index out of bounds" in err
    assert "division by zero at line 1 of <input 7>" in err
    assert err.count("send on a closed channel") == 2
    assert code == 1


def test_tasks():
    out, err, _ = session('''\
def slow(n: int) -> int:
    sleep(50)
    assert n > 0
    return n
t = spawn slow(3)
await t
bad = spawn slow(0)
await bad
slow(1)
''')
    assert out == ["3", "1"]
    assert "a task panicked; the definitions are still there, the variables are not" in err


def test_exit_status():
    assert session("os_exit(4)\nprint(1)\n") == ([], "", 4)


def test_memory_is_kept():
    out, err, _ = session('''\
xs: List[string] = []
for i in range(2000):
    xs = list_push(xs, str(i) + "abcdefghijklmnopqrstuvwxyz")
d = {"a": xs}
for i in range(200000):
    junk = str(i) + "0123456789"
gc_collect()
d["a"][1999]
''')
    assert (out, err) == (['"1999abcdefghijklmnopqrstuvwxyz"'], "")


def test_modules(tmp_path):
    (tmp_path / "geo.rw").write_text("class P:\n    x: int\n\ndef at(x: int) -> P:\n    return P(x)\n")
    out, err, _ = session('''\
import geo
import geo as g
from geo import at
p = geo.at(4)
p
g.at(5).x
at(6)
:type geo.at(1)
''', tmp_path)
    assert (out, err) == (["P(x=4)", "5", "P(x=6)", "geo.P"], "")


def test_commands():
    out, err, code = session(''':type 1 + 1
x = 1
:vars
:reset
:vars
x
:type x = 1
:what
:help
:quit
1
''')
    assert out[:2] == ["int", "x: int"]
    assert out[2].startswith("Type an expression")
    assert "1" not in out
    assert "undefined variable: x" in err
    assert "error: not an expression" in err
    assert "error: unknown command `:what`" in err
    assert code == 1


@pytest.mark.parametrize("text, complete", [
    ("x = 1\n", True), ("f(1,\n", False), ('x = """a\n', False), ('x = f"""a\n', False), ("x = (1 +\n", False),
    ('"abc\n', True), ("if x:\n", False), ("if x:\n    y = [\n", False), ("def f() -> int:\n    return 1\n", True),
    ("# note\n", True), ("x = {\n", False), ("x = )\n", True),
])
def test_is_complete(text, complete):
    assert is_complete(text) is complete


def test_cells_of_file():
    text = 'if x:\n    a\n\n    b\nelse:\n    c\n\n\nd\n# note\nmatch y:\n    case 1:\n        e\nf(1,\n2)\n'
    assert list(_cells_of_file(iter(text.splitlines(True)))) == [
        "if x:\n    a\n\n    b\nelse:\n    c\n\n\n", "d\n", "# note\n",
        "match y:\n    case 1:\n        e\n", "f(1,\n2)\n"]


def test_completion(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "geo.rw").write_text("def area(x: int) -> int:\n    return x\n")
    errors: list = []
    repl = Repl(lambda e, _: errors.append(e))
    try:
        assert repl.run("import geo\n")
        assert repl.run("class Point:\n    left: int\n    def size(self) -> int:\n        return 1\n")
        assert repl.run("point = Point(3)\n")
        assert "area" in repl.complete("geo.")
        assert {"left", "size"} <= set(repl.complete("point."))
        assert "left" in repl.complete("if true:\n    print(point.")
        assert {"point", "Point", "geo", "print", "while"} <= set(repl.complete("x = p"))
        assert "left" in repl.complete("def f(p: Point) -> int:\n    return p.")
        assert "json" in repl.complete("import ")
        assert repl.complete('"point.') == []
        assert errors == []
    finally:
        repl.close()


def test_layout_covers_nested_types():
    def program(field: T.Type) -> T.Type:
        inner = T.ClassType("Inner", None)
        inner._fields = [("v", field)]
        outer = T.ClassType("Outer", None)
        outer._fields = [("next", T.option_of(outer)), ("inner", inner)]
        return T.FutureType(T.list_of(outer))

    assert T.layout(program(T.INT)) == T.layout(program(T.INT))
    assert T.layout(program(T.INT)) != T.layout(program(T.STRING))


class Terminal:
    def __init__(self, tmp_path: Path) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "XDG_CACHE_HOME": str(tmp_path), "TERM": "xterm", "NO_COLOR": "1"}
        # Under nohup or a shell that ignores it, Ctrl-C would be ignored.
        old = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execve(COMMAND[0], COMMAND, env)
        signal.signal(signal.SIGINT, old)
        self.text = self.log = ""

    def expect(self, what: str) -> str:
        """Read until `what` comes; what came before it."""
        end = time.monotonic() + 20
        while what not in self.text:
            assert time.monotonic() < end, f"no {what!r} at the end of {self.log!r}"
            if select.select([self.fd], [], [], 0.2)[0]:
                got = os.read(self.fd, 4096).decode()
                self.text += got
                self.log += got
        before, _, self.text = self.text.partition(what)
        return before

    def type(self, text: str) -> None:
        os.write(self.fd, text.encode())


def test_terminal(tmp_path):
    t = Terminal(tmp_path)
    try:
        t.expect(">>> ")
        t.type("number = 41\n")
        t.expect(">>> ")
        t.type("def up(n: int) -> int:\n")
        t.expect("... ")
        t.type("    return n + 1\n")
        t.expect("... ")
        t.type("\n")
        t.expect(">>> ")
        t.type("up(numb\t)\n")
        t.expect("\n42\r\n")
        t.expect(">>> ")
        t.type("while true:\n")
        t.expect("... ")
        t.type("    number = number + 1\n")
        t.expect("... ")
        t.type("\n")
        time.sleep(3)
        t.type("\x03")   # the terminal may throw away what was printed around it
        time.sleep(1)
        t.type("number\n")
        t.expect("\n41\r\n")
        t.expect(">>> ")
        t.type("f(\n")
        t.expect("... ")
        t.type("\x03")
        t.expect(">>> ")
        t.type("\x04")
        end = time.monotonic() + 20
        while (done := os.waitpid(t.pid, os.WNOHANG)) == (0, 0) and time.monotonic() < end:
            if select.select([t.fd], [], [], 0.1)[0]:
                try:
                    os.read(t.fd, 4096)
                except OSError:
                    pass
        assert done == (t.pid, 0)
    finally:
        os.close(t.fd)
    assert "number" in (tmp_path / "rw" / "repl_history").read_text()
