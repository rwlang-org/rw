"""Modules of several files, and `pub` (spec 117)."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from rwc.diagnostics import CompileError, WarningPolicy
from rwc.driver import check_source
from rwc.formatter import format_source
from rwc.lexer import tokenize
from rwc.parser import ParserError, parse
from rwc.watch import snapshot

from .test_generics import REPO, _run

GEO = {
    "geo/a.rw": '''import path
from path import join
type Points = List[P]
LIMIT: int = BASE * 2
pub def total(ps: Points) -> int:
    n = 0
    for p in ps:
        n += weight(p)
    return n
pub type Table = Dict[string, Pair]
pub enum Kind:
    Round
    Flat(int)
def join_all() -> string:
    return join("a", path.join("b", "c"))
''',
    "geo/b.rw": '''import path
from path import join
type Pair = tuple[int, int]
BASE: int = 21
pub TOP: int = LIMIT
pub class P:
    x: int
    def make(x: int) -> P:
        return P(x)
pub trait Named:
    def name(self) -> string
impl Named for P:
    def name(self) -> string:
        return join_all() + join("x", "y")
def weight(p: P) -> int:
    return p.x
enum Secret:
    One
class Hidden:
    x: int
trait Inner:
    def f(self) -> int
def id[T](x: T) -> T:
    return x
''',
}


def _write(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)


def _check(tmp_path, source, files=GEO):
    _write(tmp_path, files)
    check_source(source, str(tmp_path / "main.rw"))


def _errors(tmp_path, source, files=GEO):
    with pytest.raises(CompileError) as e:
        _check(tmp_path, source, files)
    return e.value.diagnostics


def _rwc(cwd, *args):
    return subprocess.run([sys.executable, "-m", "rwc.cli", *args], capture_output=True, text=True, cwd=cwd,
                          env={**os.environ, "PYTHONPATH": str(REPO)})


@pytest.mark.parametrize("opt", ["0", "2"])
def test_example(tmp_path, opt):
    src = REPO / "examples" / "directory_module.rw"
    assert _run(src, tmp_path / "a", opt) == src.with_suffix(".rw.expected").read_text()


def test_files_see_each_other(tmp_path):
    _write(tmp_path, GEO)
    src = tmp_path / "main.rw"
    src.write_text('''import geo
from geo import P, Kind as K, Table, TOP
def kind(k: geo.Kind) -> int:
    match k:
        case K.Flat(n):
            return n
        case _:
            return 0
def main() -> int:
    t: Table = {"a": (1, 2)}
    f = geo.total
    print([geo.total([P(1), geo.P(2), geo.P.make(3)]), f([]), TOP, geo.TOP, len(t)])
    print([kind(geo.Kind.Round), kind(geo.Kind.Flat(4))])
    print(P(1).name())
    return 0
''')
    assert _run(src, tmp_path / "a", "0") == "[6, 0, 42, 42, 1]\n[0, 4]\na/b/cx/y\n"


@pytest.mark.parametrize("name, use", [
    ("weight", "x = geo.weight(geo.P(1))"),
    ("weight", "x = geo.weight"),
    ("BASE", "x = geo.BASE"),
    ("Hidden", "x = geo.Hidden(1)"),
    ("Hidden", "x: List[geo.Hidden] = []"),
    ("Pair", "x: geo.Pair = (1, 2)"),
    ("Secret", "x = geo.Secret.One"),
    ("id", "x = geo.id(1)"),
    ("id", "x: Callable[[int], int] = geo.id"),
    ("Hidden", "x = geo.Hidden.make(1)"),
])
def test_names_without_pub(tmp_path, name, use):
    d, = _errors(tmp_path, f"import geo\ndef main() -> int:\n    {use}\n    return 0\n")
    assert d.message == f"`{name}` of module 'geo' is not `pub`"
    line = GEO["geo/b.rw"].splitlines()[int(d.help.rsplit(":", 1)[1]) - 1]
    assert name in line and f"{tmp_path}/geo/b.rw:" in d.help
    assert (d.file, d.line) == (str(tmp_path / "main.rw"), 3)


@pytest.mark.parametrize("name", ["weight", "BASE", "Hidden", "Pair", "Secret", "Inner", "id"])
def test_from_import_without_pub(tmp_path, name):
    d, = _errors(tmp_path, f"from geo import {name}\n")
    assert d.message == f"`{name}` of module 'geo' is not `pub`"


def test_trait_without_pub(tmp_path):
    d, = _errors(tmp_path, "import geo\nclass C:\n    x: int\n"
                 "impl geo.Inner for C:\n    def f(self) -> int:\n        return 1\n")
    assert d.message == "`Inner` of module 'geo' is not `pub`"


def test_suggestions_and_unknown_names(tmp_path):
    d, = _errors(tmp_path, "import geo\ndef f() -> int:\n    return geo.totl([])\n")
    assert (d.message, d.help) == ("module 'geo' has no function `totl`", "did you mean `total`?")
    d, = _errors(tmp_path, "import geo\ndef f() -> int:\n    return geo.weigth(1)\n")
    assert (d.message, d.help) == ("module 'geo' has no function `weigth`", None)
    d, = _errors(tmp_path, "from geo import join\n")
    assert d.message == "`join` is an import of module 'geo'"


def test_pub_in_a_single_file(tmp_path):
    lib = {"lib.rw": "pub def a() -> int:\n    return b()\ndef b() -> int:\n    return 1\n"}
    main = "import lib\ndef main() -> int:\n    return lib.{}()\n"
    _check(tmp_path, main.format("a"), lib)
    assert _errors(tmp_path, main.format("b"), lib)[0].message == "`b` of module 'lib' is not `pub`"
    # Without any `pub`, everything is visible.
    _check(tmp_path, main.format("b"), {"lib.rw": lib["lib.rw"].replace("pub ", "")})


def test_errors_name_the_file(tmp_path):
    def errors(text):
        return [(d.file.rsplit("/", 1)[1], d.line, d.message)
                for d in _errors(tmp_path, "import geo\n", {**GEO, "geo/c.rw": text})]
    assert errors("\ndef f() -> int:\n    return \"\"\n")[0][:2] == ("c.rw", 3)
    assert errors("\n\ndef f( -> int:\n")[0][:2] == ("c.rw", 3)
    assert errors("\nx: int = `\n")[0][:2] == ("c.rw", 2)
    assert errors("\nimport nope\n")[0][:2] == ("c.rw", 2)
    assert errors("\n\ndef main() -> int:\n    return 0\n") == [
        ("c.rw", 3, "imported module 'geo' must not define 'main'")]
    assert errors("def weight() -> int:\n    return 0\n")[0][0] == "c.rw"
    d = _errors(tmp_path, "import geo\n", {**GEO, "geo/c.rw": "import b\n"})[0]
    assert d.message == "`b.rw` is a file of the same module"
    assert d.help == "remove the import; its names are visible here"
    assert errors("import json as path\n") == [("c.rw", 1, "duplicate import qualifier `path`")]


def test_warnings_name_the_file(tmp_path):
    _write(tmp_path, {**GEO, "geo/c.rw": "def f() -> int:\n    x = 1\n    return 0\n"})
    seen = []
    check_source("import geo\n", str(tmp_path / "main.rw"), WarningPolicy(seen.append))
    assert [(d.file, d.line) for d in seen] == [(str(tmp_path / "geo/c.rw"), 2)]


def test_instances_and_panics_name_the_file(tmp_path):
    files = {"geo/a.rw": "", "geo/b.rw": "pub def half(x: int, by: int) -> int:\n    return x / by\n"
             "pub def show[T](x: T) -> void:\n    print(x)\npub def f() -> void:\n    show(lambda: 1)\n"}
    d, = _errors(tmp_path, "import geo\n", {**files, "geo/b.rw": files["geo/b.rw"].replace("[T]", "[T: Show]")})
    assert d.file.endswith("geo/b.rw") and d.line == 6
    src = tmp_path / "main.rw"
    src.write_text("import geo\ndef main() -> int:\n    return geo.half(1, 0)\n")
    (tmp_path / "geo/b.rw").write_text(files["geo/b.rw"].split("pub def show")[0])
    r = _rwc(tmp_path, "run", "main.rw")
    assert r.returncode == 1 and "division by zero in half (line 2 of b.rw)" in r.stderr


def test_import_rules(tmp_path):
    main = "import geo\n"
    d, = _errors(tmp_path, main, {**GEO, "geo.rw": ""})
    assert "is both" in d.message and d.help == "rename one of them"
    (tmp_path / "geo.rw").unlink()
    d, = _errors(tmp_path, main, {**GEO, "geo/a.rw": "import other\n" + GEO["geo/a.rw"], "other.rw": "import geo\n"})
    assert d.message == "import cycle detected: main -> geo -> other -> geo"
    # Tests are not a part of the module, and neither is another project.
    _check(tmp_path, main, {**GEO, "geo/test_a.rw": "syntax error"})
    (tmp_path / "geo/rw.toml").write_text('[package]\nname = "geo"\n')
    assert "cannot find module 'geo'" in _errors(tmp_path, main)[0].message


def test_directory_in_a_dependency(tmp_path):
    _write(tmp_path, {
        "app/rw.toml": '[package]\nname = "app"\n[dependencies]\nshapes = { path = "../shapes" }\n',
        "shapes/rw.toml": '[package]\nname = "shapes"\n',
        **{f"shapes/{k}": v for k, v in GEO.items()}})
    entry = str(tmp_path / "app/main.rw")
    check_source("import shapes.geo\ndef f() -> int:\n    return geo.total([])\n", entry)
    with pytest.raises(CompileError) as e:
        check_source("import geo\n", entry)
    assert e.value.diagnostic.help == "it is in a dependency: `import shapes.geo`"


def test_parser():
    mod = parse(tokenize('pub extern "c" def a() -> int\npub: int = 1\npub pub: int = 2\npub trait: int = 3\n'))
    assert mod.public == ["a", "pub", "trait"]
    for source, message in [("pub import a\n", "an import cannot"), ("pub impl A for B:\n", "an impl cannot"),
                            ("pub\n", "expected 'import'"), ("pub pub def f() -> int:\n", "expected 'import'")]:
        with pytest.raises(ParserError, match=message):
            parse(tokenize(source))


def test_format():
    source = "pub def f[T:Eq](a:T, n: int=1)->int:\n  return n\npub class A:\n  x: int\n"
    assert format_source(source) == (
        "pub def f[T: Eq](a: T, n: int = 1) -> int:\n    return n\n\npub class A:\n    x: int\n")


def test_check_command(tmp_path):
    _write(tmp_path, GEO)
    r = _rwc(tmp_path, "check", "geo")
    assert (r.returncode, r.stdout) == (0, "geo/a.rw: ok\ngeo/b.rw: ok\n"), r.stderr
    assert _rwc(tmp_path / "geo", "check", "a.rw").stdout == "a.rw: ok\n"
    (tmp_path / "geo/b.rw").write_text(GEO["geo/b.rw"] + "x: int = y\n")
    r = _rwc(tmp_path, "check", "geo")
    assert r.returncode == 1 and r.stdout == "" and r.stderr.count("error") == 1 and "geo/b.rw:25:" in r.stderr
    # Files that import each other are modules of their own.
    _write(tmp_path, {"libs/a.rw": "pub def f() -> int:\n    return 1\n",
                      "libs/b.rw": "import a\npub def f() -> int:\n    return a.f()\n"})
    assert _rwc(tmp_path, "check", "libs").returncode == 0


def test_test_command(tmp_path):
    _write(tmp_path, {**GEO, "test_geo.rw": "import geo\npub def helper() -> int:\n    return 0\n"
                      "def test_total() -> void:\n    assert_eq(geo.total([]), helper())\n"})
    r = _rwc(tmp_path, "test")
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr


def test_watch_sees_the_files(tmp_path):
    _write(tmp_path, {**GEO, "main.rw": "import geo\n"})
    assert str(tmp_path / "geo/a.rw") in snapshot(tmp_path / "main.rw")
