"""rw.toml and the import search path (spec 105)."""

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


def test_path_dependency(tmp_path):
    write(tmp_path, {
        "app/rw.toml": PKG + '[dependencies]\nshapes = { path = "../shapes" }\n',
        "app/main.rw": MAIN,
        "shapes/geo.rw": GEO,      # a dependency does not need a manifest
    })
    assert Path(load(tmp_path / "app/main.rw").paths["geo"]) == tmp_path / "shapes/geo.rw"


def test_root_comes_before_dependencies_and_they_before_the_stdlib(tmp_path):
    toml = PKG + '[dependencies]\nlib = { path = "lib" }\n'
    write(tmp_path, {"rw.toml": toml, "geo.rw": GEO, "lib/geo.rw": GEO, "lib/json.rw": GEO,
                     "main.rw": "import json\n" + MAIN})
    prog = load(tmp_path / "main.rw")
    assert Path(prog.paths["geo"]) == tmp_path / "geo.rw"
    assert Path(prog.paths["json"]) == tmp_path / "lib/json.rw"


def test_dependencies_of_dependencies_and_cycles(tmp_path):
    write(tmp_path, {
        "app/rw.toml": PKG + '[dependencies]\na = { path = "../a" }\n',
        "app/main.rw": "import one\ndef main() -> int:\n    return one.f()\n",
        "a/rw.toml": '[package]\nname = "a"\n[dependencies]\nb = { path = "../b" }\n',
        "a/one.rw": "import geo\ndef f() -> int:\n    return geo.area(1, 1)\n",
        "b/rw.toml": '[package]\nname = "b"\n[dependencies]\na = { path = "../a" }\napp = { path = "../app" }\n',
        "b/geo.rw": GEO,
    })
    assert Path(load(tmp_path / "app/main.rw").paths["geo"]) == tmp_path / "b/geo.rw"


def test_module_in_two_dependencies(tmp_path):
    toml = PKG + '[dependencies]\na = { path = "a" }\nb = { path = "b" }\n'
    write(tmp_path, {"rw.toml": toml, "main.rw": MAIN, "a/geo.rw": GEO, "b/geo.rw": GEO})
    d = error(tmp_path / "main.rw")
    assert (d.message, d.line) == ("module 'geo' is in more than one dependency: a, b", 1)


def test_missing_module_names_every_place(tmp_path):
    toml = PKG + '[dependencies]\na = { path = "a" }\n'
    write(tmp_path, {"rw.toml": toml, "src/main.rw": MAIN, "a/x.rw": GEO})
    msg = error(tmp_path / "src/main.rw").message
    places = [tmp_path / "src/geo.rw", tmp_path / "geo.rw", tmp_path / "a/geo.rw"]
    assert f"looked for {', '.join(map(str, places))} and " in msg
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
        "twice.rw": "import geo\ndef twice(n: int) -> int:\n    return geo.area(n, 2)\n",
        "examples/main.rw": MAIN,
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
