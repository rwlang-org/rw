"""Incremental builds, `--incremental` (spec 126)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time

import pytest

from rwc import incremental
from rwc.diagnostics import CompileError, WarningPolicy
from rwc.driver import compile_source
from rwc.loader import load_program
from rwc.sema import Sema

from .test_generics import REPO

LIB = '''import base

BONUS: int = 100

class Box:
    v: int

# Only for this module.
def _twice(x: int) -> int:
    return x * 2

def plain(x: int) -> int:
    return _twice(x) + base.one()

def pick[T](xs: List[T], i: int) -> T:
    if i >= len(xs):
        panic("no such element")
    return xs[i]

def make(v: int = 7) -> Box:
    return Box(v)
'''
BASE = "def one() -> int:\n    return 1\n"
OTHER = "import lib\n\ndef first(xs: List[int]) -> int:\n    return lib.pick(xs, 0)\n"
MAIN = '''import lib
import other

def main() -> int:
    print(lib.plain(20))
    print(lib.pick([5, 6], 1) + other.first([7]))
    print(lib.make().v + lib.BONUS)
    return 0
'''
ALL = {None, "lib", "base", "other"}


class Project:
    """A program in a directory, and what the last build of it did."""

    def __init__(self, path, monkeypatch):
        self.dir = path / "project"
        self.dir.mkdir()
        self.exe = path / "out"
        self.warnings: list = []
        self.compiled: set = set()
        self.checked: set = set()
        monkeypatch.setenv("XDG_CACHE_HOME", str(path / "cache"))
        self.cache = path / "cache" / "rw" / "build"
        generate, check = incremental.generate_module, Sema._check_func

        def generate_module(program, sema, name, *args):
            self.compiled.add(name)
            return generate(program, sema, name, *args)

        def check_func(sema, fn):
            self.checked.add((sema.current_module, fn.name))
            check(sema, fn)
        monkeypatch.setattr(incremental, "generate_module", generate_module)
        monkeypatch.setattr(Sema, "_check_func", check_func)

    def write(self, **files):
        for name, text in files.items():
            (self.dir / f"{name}.rw").write_text(text)

    def edit(self, name, old, new):
        path = self.dir / f"{name}.rw"
        text = path.read_text()
        assert text.count(old) == 1
        path.write_text(text.replace(old, new))

    def build(self, as_error=False, **options):
        """The names of the modules that were compiled."""
        self.compiled, self.checked, self.warnings = set(), set(), []
        main = self.dir / "main.rw"
        compile_source(main.read_text(), str(main), self.exe, incremental=True,
                       warnings=WarningPolicy(self.warnings.append, as_error=as_error), **options)
        return self.compiled

    def run(self):
        return subprocess.run([str(self.exe)], capture_output=True, text=True, timeout=60)


@pytest.fixture
def project(tmp_path, monkeypatch):
    p = Project(tmp_path, monkeypatch)
    p.write(lib=LIB, base=BASE, other=OTHER, main=MAIN)
    return p


def test_compiles_only_what_changed(project):
    assert project.build() == ALL
    assert project.run().stdout == "41\n13\n107\n"
    assert project.build() == set()
    assert project.run().stdout == "41\n13\n107\n"
    project.edit("lib", "x * 2", "x * 3")
    assert project.build() == {"lib"}
    assert project.run().stdout == "61\n13\n107\n"
    project.edit("lib", "x * 3", "x * 2")   # as it was before
    assert project.build() == set()
    assert project.run().stdout == "41\n13\n107\n"


def test_does_not_check_the_bodies_of_other_modules(project):
    project.build()
    assert {m for m, _ in project.checked} == ALL
    project.edit("base", "return 1", "return 2")
    project.build()
    assert project.checked == {("base", "one")}
    assert project.run().stdout.startswith("42\n")


@pytest.mark.parametrize("name, old, new, compiled, out", [
    # Places do not count, and neither do comments.
    ("lib", "# Only", "# A comment.\n\n# Only", {"lib", None, "other"}, "41\n13\n107\n"),   # moves pick()
    ("base", "def one", "# A comment.\ndef one", {"base"}, "41\n13\n107\n"),
    # Everybody who can see a declaration.
    ("base", "def one() -> int:", "def one(x: int = 4) -> int:", ALL, "41\n13\n107\n"),
    ("base", "return 1", "return 1\n\ndef two() -> int:\n    return 2", ALL, "41\n13\n107\n"),
    ("lib", "100", "200", {None, "lib", "other"}, "41\n13\n207\n"),
    ("lib", "v: int = 7", "v: int = 8", {None, "lib", "other"}, "41\n13\n108\n"),
    ("lib", "    v: int\n\n", "    u: int\n    v: int = 3\n\n", {None, "lib", "other"}, "41\n13\n103\n"),
    # The users of a generic function have copies of it.
    ("lib", "return xs[i]", "return xs[len(xs) - 1 - i]", {None, "lib", "other"}, "41\n12\n107\n"),
    ("other", "pick(xs, 0)", "pick([1, 2], 1)", {"other"}, "41\n8\n107\n"),
])
def test_what_an_edit_compiles(project, name, old, new, compiled, out):
    project.build()
    project.edit(name, old, new)
    assert project.build() == compiled
    assert project.run().stdout == out


def test_errors_in_unchanged_modules(project):
    project.build()
    project.edit("lib", "def pick[T](xs: List[T], i: int)", "def pick[T](xs: List[T], i: float)")
    with pytest.raises(CompileError):
        project.build()
    project.write(lib=LIB.replace("def make", "pub def make"))   # hides the rest
    with pytest.raises(CompileError) as e:
        project.build()
    assert {d.file.rsplit("/", 1)[-1] for d in e.value.diagnostics} == {"main.rw", "other.rw"}
    project.write(lib=LIB)
    assert project.build() == set()


def test_panics_say_the_right_line(project):
    project.write(main="import lib\n\ndef main() -> int:\n    return lib.pick([1], 3)\n")
    project.build()
    assert "no such element" in project.run().stderr
    project.write(main=MAIN.replace("print(lib.plain(20))", "print(lib.div(1, 0))"),
                  lib=LIB + "\ndef div(a: int, b: int) -> int:\n    return a / b\n")
    project.build()
    line = len(LIB.splitlines()) + 3
    assert f"(line {line})" in project.run().stderr
    project.edit("lib", "# Only", "#\n# Only")
    project.build()
    assert f"(line {line + 1})" in project.run().stderr


def test_an_impl_is_seen_everywhere(project):
    project.write(
        base="class Cat:\n    age: int\n",
        lib="import base\n\ntrait Named:\n    def name(self) -> string\n    def twice(self) -> string:\n"
            "        return self.name() + self.name()\n\n"
            "impl Named for base.Cat:\n    def name(self) -> string:\n        return \"cat\"\n",
        other="import base\n\ndef show(c: base.Cat) -> string:\n    return c.twice()\n",
        main="import base\nimport lib\nimport other\n\ndef main() -> int:\n    c = base.Cat(1)\n"
             "    print(other.show(c) + c.twice())\n    return 0\n")
    project.build()
    assert project.run().stdout == "catcatcatcat\n"
    project.edit("lib", '"cat"', '"dog"')
    assert project.build() == {"lib"}
    assert project.run().stdout == "dogdogdogdog\n"
    project.write(lib="")
    with pytest.raises(CompileError) as e:
        project.build()
    assert any(d.file.endswith("other.rw") for d in e.value.diagnostics)


def test_the_same_helpers_in_two_modules(project):
    body = '''    fs = [spawn base.one()]
    d: Dict[Tuple[int, string], int] = {(1, "a"): 2}
    f = base.one
    g: Callable[[int], int] = lambda x: x + f()
    print((await fs[0], d, [Some(1)] == [None], g(1)))
'''
    project.write(other=f"import base\n\ndef go() -> void:\n{body}",
                  main=f"import base\nimport other\n\ndef main() -> int:\n{body}    other.go()\n    return 0\n")
    project.build()
    line = '(1, {(1, "a"): 2}, false, 2)\n'
    assert project.run().stdout == line * 2


def test_warnings_are_reported_again(project):
    project.edit("other", "    return", "    unused = 1\n    return")
    for compiled in (ALL, set()):
        assert project.build() == compiled
        assert [(w.code, w.line, w.file) for w in project.warnings] == [
            ("unused-variable", 4, str(project.dir / "other.rw"))]
    with pytest.raises(CompileError):
        project.build(as_error=True)


def test_options_have_their_own_objects(project):
    for options in ({"opt_level": 0}, {"opt_level": 2}, {"opt_level": 2, "checked": False}, {"debug": True}):
        assert project.build(**options) == ALL
        assert project.run().stdout == "41\n13\n107\n"
        assert project.build(**options) == set()


@pytest.mark.skipif(shutil.which("lldb") is None or sys.platform != "darwin", reason="needs lldb on macOS")
def test_debug_information(project):
    project.build(debug=True)
    for entry in project.cache.iterdir():
        entry.unlink()
    r = subprocess.run(["lldb", "-b", "-o", "b base.rw:2", "-o", "run", "-o", "bt", str(project.exe)],
                       capture_output=True, text=True, timeout=120)
    assert "base.rw:2" in r.stdout and "lib.rw:13" in r.stdout and "main.rw:5" in r.stdout


def test_directory_module(project):
    (project.dir / "lib.rw").unlink()
    (project.dir / "lib").mkdir()
    pub = re.sub(r"^(def [a-z]|class|[A-Z])", r"pub \1", LIB, flags=re.M)
    (project.dir / "lib" / "a.rw").write_text(pub)
    (project.dir / "lib" / "b.rw").write_text("pub def div(a: int) -> int:\n    u = 1\n    return _twice(a) / 0\n")
    project.build()
    assert [(w.file, w.line) for w in project.warnings] == [(str(project.dir / "lib" / "b.rw"), 2)]
    (project.dir / "lib" / "b.rw").write_text("pub def div(a: int) -> int:\n    return _twice(a) / 0\n")
    assert project.build() == {"lib"}
    project.edit("main", "lib.plain(20)", "lib.div(1)")
    assert project.build() == {None}
    assert "(line 2 of b.rw)" in project.run().stderr


def test_a_damaged_cache(project):
    project.build()
    metas = sorted(project.cache.glob("*.json"))
    assert len(metas) == 4
    metas[0].write_text("{")
    metas[1].with_suffix(".o").unlink()
    metas[2].unlink()
    assert len(project.build()) == 3
    assert project.run().stdout == "41\n13\n107\n"


def test_old_objects_are_deleted(project):
    project.build()
    old = time.time() - 30 * 24 * 60 * 60
    gone, *_ = metas = sorted(project.cache.glob("*.json"))
    os.utime(gone, (old, old))
    os.utime(gone.with_suffix(".o"), (old, old))
    os.utime(metas[1].with_suffix(".o"), (old, old))   # but used since
    project.write(main="def main() -> int:\n    return 0\n")
    project.build()
    assert gone.exists()   # cleaned today
    os.utime(project.cache / "cleaned", (old, old))
    project.build()
    assert not gone.exists() and not gone.with_suffix(".o").exists()
    assert metas[1].exists() and metas[1].with_suffix(".o").exists()


@pytest.mark.parametrize("before, after, same", [
    ("def f(x: int) -> int:\n    return x\n", "\n# c\ndef f(x: int) -> int:\n    y = x\n    return y\n", True),
    ("def f(x: int) -> int:\n    return x\n", "def f(y: int) -> int:\n    return y\n", False),
    ("def f(x: int) -> int:\n    return x\n", "pub def f(x: int) -> int:\n    return x\n", False),
    ("def f[T](x: T) -> T:\n    return x\n", "\ndef f[T](x: T) -> T:\n    return x\n", False),
    ("class A:\n    def m(self) -> int:\n        return 1\n",
     "class A:\n    def m(self) -> int:\n        return 2\n", True),
    ("class A[T]:\n    x: T\n    def m(self) -> int:\n        return 1\n",
     "class A[T]:\n    x: T\n    def m(self) -> int:\n        return 2\n", False),
    ("trait A:\n    def m(self) -> int:\n        return 1\n",
     "trait A:\n    def m(self) -> int:\n        return 2\n", False),
    ("enum E:\n    A\n    B\n", "enum E:\n    B\n    A\n", False),
    ("type A = int\n", "type A = float\n", False),
    ("X: float = 1.0\n", "X: float = 1.5\n", False),
])
def test_interface(tmp_path, before, after, same):
    a, b = (incremental.interface(load_program(text, str(tmp_path / "m.rw")).root) for text in (before, after))
    assert (a == b) is same


def test_command_line(project):
    main = str(project.dir / "main.rw")
    rwc = [sys.executable, "-m", "rwc.cli"]
    r = subprocess.run([*rwc, "run", "--incremental", main], capture_output=True, text=True, cwd=REPO)
    assert r.stdout == "41\n13\n107\n"
    assert len(list(project.cache.glob("*.o"))) == 4
    env = {**os.environ, "RW_INCREMENTAL": "1"}
    other = "-O1"   # neither the default nor the level that CI sets
    r = subprocess.run([*rwc, "build", other, main, "-o", str(project.exe)], cwd=REPO, env=env)
    assert r.returncode == 0 and project.run().stdout == "41\n13\n107\n"
    assert len(list(project.cache.glob("*.o"))) == 8
