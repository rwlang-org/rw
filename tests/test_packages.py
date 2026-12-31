"""Git dependencies and rw.lock (spec 107). Uses local file:// repositories."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rwc.lockfile import GitSource, read_lock
from rwc.manifest import check_source
from rwc.packages import PackageError, edit_dependency

GEO = "def area(w: int, h: int) -> int:\n    return w * h\n"
MAIN = "import shapes.geo\ndef main() -> int:\n    print(geo.area(2, 3))\n    return 0\n"


def git(repo: Path, *args: str) -> str:
    env = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.com"}
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


class World:
    """A project `app` and any number of repositories, with an own cache."""

    def __init__(self, root: Path) -> None:
        self.root, self.app, self.cache = root, root / "app", root / "cache"
        write(self.app, {"rw.toml": '[package]\nname = "app"\n', "main.rw": MAIN})

    def repo(self, name: str, files: dict[str, str], tag: str = "") -> str:
        """Commit `files` to the repository `name`; returns the commit."""
        path = self.root / name
        if not path.exists():
            path.mkdir()
            git(path, "init", "-q", "-b", "main")
        write(path, files)
        git(path, "add", "-A")
        git(path, "commit", "-q", "--allow-empty", "-m", "x")
        if tag:
            git(path, "tag", "-f", tag)
        return git(path, "rev-parse", "HEAD")

    def url(self, name: str) -> str:
        return f"file://{self.root / name}"

    def rwc(self, *args: str, ok: bool = True) -> str:
        env = os.environ | {"XDG_CACHE_HOME": str(self.cache)}
        r = subprocess.run([sys.executable, "-m", "rwc.cli", *args], cwd=self.app, env=env, capture_output=True, text=True)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r.stdout if ok else r.stderr

    def toml(self) -> str:
        return (self.app / "rw.toml").read_text()

    def lock(self):
        return {e.source.url.rsplit("/", 1)[-1]: e for e in read_lock(self.app / "rw.lock").values()}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def pkg(name: str, deps: str = "") -> str:
    return f'[package]\nname = "{name}"\n[dependencies]\n{deps}'


def test_add_build_offline_and_remove(world):
    commit = world.repo("shapes", {"rw.toml": pkg("shapes"), "geo.rw": GEO, "README.md": "x", "LICENSE": "l"}, "v0.1.0")
    out = world.rwc("add", world.url("shapes"))
    assert f"added shapes: {world.url('shapes')} tag v0.1.0" in out
    assert world.toml().endswith(f'[dependencies]\nshapes = {{ git = "{world.url("shapes")}", tag = "v0.1.0" }}\n')
    entry = world.lock()["shapes"]
    assert entry.commit == commit
    kept = world.cache / "rw/packages" / f"{entry.directory.name}"
    assert sorted(p.name for p in kept.iterdir()) == ["LICENSE", "geo.rw", "rw.toml"]
    (world.root / "shapes").rename(world.root / "gone")      # no network from here on
    assert world.rwc("run", "main.rw") == "6\n"
    world.rwc("fetch", "--locked")
    world.rwc("remove", "shapes")
    assert "shapes" not in world.toml() and world.lock() == {}
    assert "no dependency `shapes`" in world.rwc("remove", "shapes", ok=False)


def test_add_picks_the_newest_release_or_head(world):
    world.repo("shapes", {"geo.rw": GEO}, "v0.9.0")
    world.repo("shapes", {}, "v0.10.0")
    head = world.repo("shapes", {}, "v0.11.0-rc1")
    world.rwc("add", world.url("shapes"))
    assert 'tag = "v0.10.0"' in world.toml()
    world.rwc("add", world.url("shapes"), "--rev", head)     # changes the entry
    assert f'rev = "{head}"' in world.toml() and "v0.10.0" not in world.toml()
    other = world.repo("my-lib", {"x.rw": GEO})
    world.rwc("add", world.url("my-lib"))                    # no tags, no manifest
    assert f'my_lib = {{ git = "{world.url("my-lib")}", rev = "{other}" }}' in world.toml()
    world.rwc("add", world.url("my-lib"), "--name", "lib2")
    assert "lib2 = " in world.toml()


def test_a_moved_tag_does_not_change_a_locked_build(world):
    first = world.repo("shapes", {"geo.rw": GEO}, "v1.0.0")
    world.rwc("add", world.url("shapes"), "--name", "shapes")
    world.repo("shapes", {"geo.rw": GEO.replace("w * h", "0")}, "v1.0.0")
    subprocess.run(["rm", "-rf", str(world.cache)], check=True)
    assert "is not fetched; run `rwc fetch`" in world.rwc("run", "main.rw", ok=False)
    world.rwc("fetch", "--locked")
    assert world.lock()["shapes"].commit == first
    assert world.rwc("run", "main.rw") == "6\n"


def test_changed_contents_are_refused(world):
    world.repo("shapes", {"geo.rw": GEO}, "v1.0.0")
    world.rwc("add", world.url("shapes"))
    cached = next(world.cache.glob("rw/packages/*/geo.rw"))
    cached.write_text(GEO.replace("w * h", "0"))
    err = world.rwc("run", "main.rw", ok=False)
    assert "does not match rw.lock" in err and "rw.toml:5:1" in err
    world.rwc("fetch")                                       # repairs the cache
    assert world.rwc("run", "main.rw") == "6\n"
    lock = world.app / "rw.lock"
    h = world.lock()["shapes"].hash
    lock.write_text(lock.read_text().replace(h, "sha256:" + "0" * 64))
    assert "does not match rw.lock" in world.rwc("fetch", ok=False)


def test_manifest_edited_by_hand(world):
    world.repo("shapes", {"geo.rw": GEO}, "v1.0.0")
    write(world.app, {"rw.toml": pkg("app", f'shapes = {{ git = "{world.url("shapes")}", tag = "v1.0.0" }}\n')})
    assert "is not in rw.lock; run `rwc fetch`" in world.rwc("run", "main.rw", ok=False)
    assert "--locked does not allow" in world.rwc("fetch", "--locked", ok=False)
    assert not (world.app / "rw.lock").exists()
    world.rwc("fetch")
    assert world.rwc("run", "main.rw") == "6\n"


def test_dependencies_of_dependencies(world):
    world.repo("base", {"n.rw": "def n() -> int:\n    return 1\n"}, "v1.0.0")
    world.repo("base", {"n.rw": "def n() -> int:\n    return 2\n"}, "v2.0.0")
    for name, tag in (("a", "v1.0.0"), ("b", "v2.0.0")):
        world.repo(name, {"rw.toml": pkg(name, f'base = {{ git = "{world.url("base")}", tag = "{tag}" }}\n'),
                          f"{name}.rw": f"import base.n as m\ndef {name}() -> int:\n    return m.n()\n"}, "v0.1.0")
    world.rwc("add", world.url("a"))
    assert set(world.lock()) == {"a", "base"}
    before = world.toml(), (world.app / "rw.lock").read_text()
    err = world.rwc("add", world.url("b"), ok=False)
    assert "needs " in err and "choose a version in" in err
    assert (world.toml(), (world.app / "rw.lock").read_text()) == before      # nothing half done
    # The project's own choice settles it.
    world.rwc("add", world.url("base"), "--tag", "v2.0.0")
    world.rwc("add", world.url("b"))
    write(world.app, {"main.rw": "import a.a\nimport b.b\ndef main() -> int:\n    print(a.a() + b.b())\n    return 0\n"})
    assert world.rwc("run", "main.rw") == "4\n"


def test_nothing_of_the_repository_runs_or_escapes(world):
    path = world.root / "shapes"
    world.repo("shapes", {"geo.rw": GEO, "dir/x.rw": GEO, ".gitattributes": "*.rw filter=evil export-subst\n"})
    (path / "link.rw").symlink_to("/etc/passwd")
    world.repo("shapes", {}, "v1.0.0")
    world.rwc("add", world.url("shapes"))
    kept = next(world.cache.glob("rw/packages/*"))
    assert sorted(str(p.relative_to(kept)) for p in kept.rglob("*") if p.is_file()) == ["dir/x.rw", "geo.rw"]


def test_fetched_package_cannot_use_a_path_outside_itself(world):
    world.repo("shapes", {"rw.toml": pkg("shapes", 'x = { path = "../.." }\n'), "geo.rw": GEO}, "v1.0.0")
    assert "cannot use a path outside itself" in world.rwc("add", world.url("shapes"), ok=False)
    assert "shapes" not in world.toml()


def test_missing_repository_and_tag(world):
    assert "cannot be fetched" in world.rwc("add", world.url("nothing"), ok=False)
    world.repo("shapes", {"geo.rw": GEO})
    assert "cannot be fetched" in world.rwc("add", world.url("shapes"), "--tag", "v9", ok=False)
    (world.app / "rw.toml").unlink()
    assert "no rw.toml in" in world.rwc("fetch", ok=False)


@pytest.mark.parametrize("text", ["version = 2\n", "x", "version = 1\npackage = 3\n",
                                  'version = 1\n[[package]]\ngit = "u"\ntag = "t"\ncommit = "../x"\nhash = "y"\n'])
def test_bad_lock_file(world, text):
    write(world.app, {"rw.lock": text, "rw.toml": pkg("app", 'a = { git = "https://e.com/a", tag = "v1" }\n')})
    err = world.rwc("check", "main.rw", ok=False)
    assert "cannot use rw.lock" in err and "Traceback" not in err


@pytest.mark.parametrize("url, tag, rev, ok", [
    ("https://example.com/a/b.git", "v1.0", "", True),
    ("ssh://git@example.com/a", "v1.0", "", True),
    ("https://example.com/a", "", "a" * 40, True),
    ("http://example.com/a", "v1", "", False),
    ("ext::sh -c id", "v1", "", False),
    ("--upload-pack=id", "v1", "", False),
    ("git@example.com:a/b", "v1", "", False),
    ("https://user:secret@example.com/a", "v1", "", False),
    ("https://token@example.com/a", "v1", "", False),
    ("https://example.com/a b", "v1", "", False),
    ("https://example.com/a", "--exec=id", "", False),
    ("https://example.com/a", "a..b", "", False),
    ("https://example.com/a", "x:y", "", False),
    ("https://example.com/a", "", "main", False),
])
def test_check_source(url, tag, rev, ok):
    assert (check_source(GitSource(url, tag, rev)) is None) == ok


LINE = 'b = { git = "https://e.com/b", tag = "v2" }'


@pytest.mark.parametrize("before, name, line, after", [
    ('[package]\nname = "a"\n', "b", LINE, f'[package]\nname = "a"\n\n[dependencies]\n{LINE}\n'),
    ('[dependencies]\na = 1 # keep\n\n[package]\nname = "x"\n', "b", LINE,
     f'[dependencies]\na = 1 # keep\n{LINE}\n\n[package]\nname = "x"\n'),
    ('[dependencies]\n"b" = 1\nbb = 2\n', "b", LINE, f"[dependencies]\n{LINE}\nbb = 2\n"),
    ('[dependencies]\nb = 1\nbb = 2\n', "b", None, "[dependencies]\nbb = 2\n"),
    ('[dependencies.b]\npath = "x"\n[package]\nname = "x"\n', "b", None, '[package]\nname = "x"\n'),
])
def test_edit_dependency(before, name, line, after):
    assert edit_dependency(before, name, line) == after


def test_edit_gives_up_on_unusual_layouts():
    with pytest.raises(PackageError, match="edit it by hand"):
        edit_dependency('dependencies = { b = 1 }\n', "b", None)
