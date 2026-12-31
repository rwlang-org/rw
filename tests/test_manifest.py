"""rw.toml, and the packages that imports resolve in (specs 105 and 106)."""

import subprocess
import sys
from pathlib import Path

import pytest

import rwc.manifest as M
from rwc.diagnostics import CompileError
from rwc.loader import load_program
from rwc.watch import snapshot

MAIN = "import geo\ndef main() -> int:\n    print(geo.area(2, 3))\n    return 0\n"
GEO = "def area(w: int, h: int) -> int:\n    return w * h\n"
PKG = '[package]\nname = "app"\n'


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def load(entry: Path):
    return load_program(entry.read_text(), str(entry))


def error(entry: Path):
    with pytest.raises(CompileError) as e:
        load(entry)
    return e.value.diagnostics[0]


def rwc(*args, cwd):
    return subprocess.run([sys.executable, "-m", "rwc.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True)


# --- search path ---

def test_import_from_the_project_root(tmp_path):
    write(tmp_path, {"rw.toml": PKG, "geo.rw": GEO, "examples/deep/main.rw": MAIN})
    prog = load(tmp_path / "examples/deep/main.rw")
    assert Path(prog.paths["geo"]) == tmp_path / "geo.rw"


def test_without_a_manifest_only_the_entry_directory(tmp_path):
    write(tmp_path, {"geo.rw": GEO, "examples/main.rw": MAIN})
    assert "cannot find module 'geo'" in error(tmp_path / "examples/main.rw").message


def test_entry_directory_comes_before_the_root(tmp_path):
    write(tmp_path, {"rw.toml": PKG, "geo.rw": GEO, "examples/geo.rw": GEO, "examples/main.rw": MAIN})
    assert Path(load(tmp_path / "examples/main.rw").paths["geo"]) == tmp_path / "examples/geo.rw"


def test_nearest_manifest_is_the_root(tmp_path):
    write(tmp_path, {"rw.toml": PKG, "geo.rw": GEO, "sub/rw.toml": PKG, "sub/main.rw": MAIN})
    assert "cannot find module 'geo'" in error(tmp_path / "sub/main.rw").message


DEP_MAIN = MAIN.replace("import geo", "import shapes.geo")


def test_path_dependency(tmp_path):
    write(tmp_path, {
        "app/rw.toml": PKG + '[dependencies]\nshapes = { path = "../shapes" }\n',
        "app/main.rw": DEP_MAIN,
        "shapes/geo.rw": GEO,      # a dependency does not need a manifest
    })
    assert Path(load(tmp_path / "app/main.rw").paths["geo"]) == tmp_path / "shapes/geo.rw"


def test_dependency_module_needs_its_package(tmp_path):
    write(tmp_path, {"rw.toml": PKG + '[dependencies]\nshapes = { path = "s" }\n', "s/geo.rw": GEO, "main.rw": MAIN})
    d = error(tmp_path / "main.rw")
    assert "cannot find module 'geo'" in d.message
    assert d.help == "it is in a dependency: `import shapes.geo`"


def test_unknown_dependency(tmp_path):
    write(tmp_path, {"rw.toml": PKG + '[dependencies]\nshape = { path = "s" }\n', "s/geo.rw": GEO, "main.rw": DEP_MAIN})
    d = error(tmp_path / "main.rw")
    assert d.message == f"no dependency `shapes` in {tmp_path / 'rw.toml'}"
    assert d.help == "did you mean `shape`?"
    (tmp_path / "rw.toml").unlink()
    assert "a missing rw.toml" in error(tmp_path / "main.rw").message


def test_module_missing_from_a_dependency(tmp_path):
    write(tmp_path, {"rw.toml": PKG + '[dependencies]\nshapes = { path = "s" }\n', "s/x.rw": GEO, "main.rw": DEP_MAIN,
                     "geo.rw": GEO})
    assert error(tmp_path / "main.rw").message == \
        f"cannot find module 'shapes.geo' (looked for {tmp_path / 's/geo.rw'})"


def test_dependencies_of_dependencies_and_cycles(tmp_path):
    write(tmp_path, {
        "app/rw.toml": PKG + '[dependencies]\na = { path = "../a" }\n',
        "app/main.rw": "import a.one\ndef main() -> int:\n    return one.f()\n",
        "app/base.rw": "def n() -> int:\n    return 1\n",
        "a/rw.toml": '[package]\nname = "a"\n[dependencies]\nb = { path = "../b" }\n',
        "a/one.rw": "import b.geo\ndef f() -> int:\n    return geo.area(1, 1)\n",
        "b/rw.toml": '[package]\nname = "b"\n[dependencies]\na = { path = "../a" }\napp = { path = "../app" }\n',
        "b/geo.rw": "import app.base\n" + GEO,
    })
    prog = load(tmp_path / "app/main.rw")
    assert set(prog.modules) == {"one", "geo", "base"}
    # Only a package's own dependencies can be imported.
    write(tmp_path, {"app/main.rw": "import b.geo\ndef main() -> int:\n    return 0\n"})
    assert error(tmp_path / "app/main.rw").message.startswith("no dependency `b`")


def test_cycle_between_modules_of_two_packages(tmp_path):
    write(tmp_path, {
        "app/rw.toml": PKG + '[dependencies]\na = { path = "../a" }\n',
        "app/main.rw": "import two\ndef main() -> int:\n    return 0\n",
        "app/two.rw": "import a.one\n",
        "a/rw.toml": '[package]\nname = "a"\n[dependencies]\napp = { path = "../app" }\n',
        "a/one.rw": "import app.two\n",
    })
    assert error(tmp_path / "app/main.rw").message == "import cycle detected: main -> two -> one -> two"


# Three packages with a `util` each, a `json` that is not the stdlib's, and
# records with the same name.
SAME_NAMES = {
    "app/rw.toml": PKG + '[dependencies]\na = { path = "../a" }\nb = { path = "../b" }\n',
    "app/json.rw": "class Value:\n    n: int\ndef name() -> string:\n    return \"app json\"\n",
    "app/util.rw": "def name() -> string:\n    return \"app\"\n",
    "app/main.rw": """import a.lib as la
import b.lib as lb
import util
import json
import b.util as bu

def main() -> int:
    print(f"{util.name()} {la.name()} {lb.name()} {bu.name()} {json.name()}")
    print(json.Value(1))
    print(la.parse("[1, 2]"))
    f = bu.name
    print(await (spawn la.name()) + f())
    return 0
""",
    "a/util.rw": "LIMIT: int = 1\nclass Value:\n    a: int\ndef name() -> string:\n    return \"a\"\n",
    "a/lib.rw": "import util\nimport json\ndef name() -> string:\n    return util.name() + str(util.LIMIT)\n"
                "def parse(s: string) -> int:\n    return unwrap(json.parse(s)).size()\n",
    "b/util.rw": "LIMIT: int = 2\nclass Value:\n    b: int\ndef name() -> string:\n    return \"b\"\n",
    "b/lib.rw": "from util import name as n, LIMIT, Value\ndef name() -> string:\n    return n() + str(Value(LIMIT).b)\n",
}


@pytest.mark.parametrize("opt", ["0", "2"])
def test_same_module_names_in_every_package(tmp_path, opt):
    write(tmp_path, SAME_NAMES)
    r = rwc("run", "-O", opt, "app/main.rw", cwd=tmp_path)
    assert (r.returncode, r.stdout.splitlines()) == \
        (0, ["app a1 b2 b app json", "Value(n=1)", "2", "a1b"]), r.stderr


def test_same_type_names_are_told_apart_in_errors(tmp_path):
    main = """import a.util as ua
import b.util as ub
def main() -> int:
    v: ua.Value = ub.Value(1)
    return 0
"""
    write(tmp_path, SAME_NAMES | {"app/main.rw": main})
    r = rwc("check", "app/main.rw", cwd=tmp_path)
    assert r.returncode == 1
    assert "`util.Value`" in r.stderr and "`b/util.Value`" in r.stderr


def test_missing_module_names_every_place(tmp_path):
    toml = PKG + '[dependencies]\na = { path = "a" }\n'
    write(tmp_path, {"rw.toml": toml, "src/main.rw": MAIN, "a/x.rw": GEO})
    msg = error(tmp_path / "src/main.rw").message
    places = [tmp_path / "src/geo.rw", tmp_path / "geo.rw"]
    assert f"looked for {places[0]}, {places[1]} and " in msg
    assert msg.endswith("stdlib/geo.rw)")


def test_paths_are_relative_to_the_working_directory(tmp_path, monkeypatch):
    write(tmp_path, {"rw.toml": PKG, "geo.rw": GEO, "examples/main.rw": MAIN})
    monkeypatch.chdir(tmp_path)
    assert load(Path("examples/main.rw")).paths["geo"] == "geo.rw"
    monkeypatch.chdir(tmp_path / "examples")
    assert Path(load(Path("main.rw")).paths["geo"]) == tmp_path / "geo.rw"


# --- the manifest file ---

@pytest.mark.parametrize("text, line, col, message", [
    ("", 1, 1, "needs a [package] table"),
    ("[package]\n", 1, 2, "needs a [package] table"),
    ("package = 1\n", 1, 1, "`package` must be a table"),
    ('[package]\nname = "a b"\n', 2, 1, "package name 'a b' must be"),
    ("[package]\nname = 3\n", 2, 1, "`package.name` must be a string"),
    ('[package]\nname = "a"\nnmae = "b"\n', 3, 1, "unknown key `package.nmae` (known: name, version, rw)"),
    ('[package]\nname = "a"\n\n[dependency]\n', 4, 2, "unknown key `dependency` (known: package, dependencies)"),
    ('[package]\nname = "a"\nrw = "0.1"\n', 3, 1, 'must look like ">=0.1.1"'),
    ('[package]\nname = "a"\nrw = ">=0.1.x"\n', 3, 1, 'must look like ">=0.1.1"'),
    ('[package]\nname = "a"\n[dependencies]\nb = "1.0"\n', 4, 1, 'must be written b = { path = "..." }'),
    ('[package]\nname = "a"\n[dependencies]\nb = { path = "" }\n', 4, 1, "`dependencies.b.path` must be a string"),
    ('[package]\nname = "a"\n[dependencies.b]\npath = "b"\ntag = "v1"\n', 3, 15, "unknown key `dependencies.b.tag`"),
    ('[package]\nname = "a"\n[dependencies]\nb = { path = "nowhere" }\n', 4, 1, "nowhere is not a directory"),
    ('[package]\nname = "a"\n[dependencies]\n"../b" = { path = "." }\n', 4, 2, "dependency name '../b' must be"),
    ('[package]\nname = "a\n', 2, 10, ""),
])
def test_manifest_errors(tmp_path, text, line, col, message):
    write(tmp_path, {"rw.toml": text, "main.rw": MAIN, "geo.rw": GEO})
    d = error(tmp_path / "main.rw")
    assert message in d.message
    assert (d.file, d.line, d.col) == (str(tmp_path / "rw.toml"), line, col)


@pytest.mark.parametrize("requirement, version, ok", [
    (">=0.1.1", "0.1.1", True),
    (">=0.1.1", "0.1.0", False),
    (">=0.1", "0.1.0", True),
    (">=0.1.9", "0.1.10", True),
    (">=0.1.1, <0.3", "0.2.9", True),
    (">=0.1.1,<0.3", "0.3.0", False),
    (">=9.0", "0.0.0+unknown", True),
])
def test_compiler_requirement(tmp_path, monkeypatch, requirement, version, ok):
    monkeypatch.setattr(M, "__version__", version)
    write(tmp_path, {"rw.toml": f'{PKG}rw = "{requirement}"\n', "main.rw": MAIN, "geo.rw": GEO})
    if ok:
        load(tmp_path / "main.rw")
    else:
        assert error(tmp_path / "main.rw").message == \
            f"this package needs rw {requirement}, but this is rwc {version}"


def test_dependency_requirement_is_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "__version__", "0.1.1")
    write(tmp_path, {"rw.toml": PKG + '[dependencies]\na = { path = "a" }\n', "main.rw": MAIN,
                     "a/rw.toml": '[package]\nname = "a"\nrw = ">=0.2"\n', "a/geo.rw": GEO})
    assert error(tmp_path / "main.rw").file == str(tmp_path / "a/rw.toml")


# --- commands ---

def test_run_check_and_test_use_the_manifest(tmp_path):
    write(tmp_path, {
        "rw.toml": PKG + '[dependencies]\nshapes = { path = "vendor/shapes" }\n',
        "vendor/shapes/geo.rw": GEO,
        "twice.rw": "import shapes.geo\ndef twice(n: int) -> int:\n    return geo.area(n, 2)\n",
        "examples/main.rw": DEP_MAIN,
        "tests/test_twice.rw": "import twice\ndef test_twice() -> void:\n    assert_eq(twice.twice(4), 8)\n",
    })
    r = rwc("run", "examples/main.rw", cwd=tmp_path)
    assert (r.returncode, r.stdout) == (0, "6\n"), r.stderr
    r = rwc("check", "main.rw", cwd=tmp_path / "examples")
    assert r.returncode == 0, r.stderr
    r = rwc("test", cwd=tmp_path)
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr


def test_manifest_error_shows_the_line(tmp_path):
    write(tmp_path, {"rw.toml": "[package]\nnmae = 1\nname = \"a\"\n", "main.rw": MAIN, "test_a.rw": "def test_a() -> void:\n    pass\n"})
    for args in (("check", "main.rw"), ("test",)):
        r = rwc(*args, cwd=tmp_path)
        assert r.returncode == 1
        assert "--> rw.toml:2:1" in r.stderr and "nmae = 1" in r.stderr


def test_watch_sees_dependencies_and_manifests(tmp_path):
    toml = PKG + '[dependencies]\nlib = { path = "../lib" }\n'
    write(tmp_path, {"app/rw.toml": toml, "app/one.rw": GEO, "app/src/main.rw": MAIN, "lib/geo.rw": GEO})
    entry = tmp_path / "app/src/main.rw"
    seen = {str(Path(p).relative_to(tmp_path)) for p in snapshot(entry)}
    assert seen == {"app/rw.toml", "app/one.rw", "app/src/main.rw", "lib/geo.rw"}


def test_watch_waits_for_a_broken_manifest(tmp_path):
    write(tmp_path, {"rw.toml": "[package\n", "src/main.rw": MAIN})
    seen = {str(Path(p).relative_to(tmp_path)) for p in snapshot(tmp_path / "src/main.rw")}
    assert seen == {"rw.toml", "src/main.rw"}
