"""The project manifest `rw.toml`, and where `import` looks (specs 105 to 107)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NoReturn, Optional, Union

from . import __version__
from .diagnostics import CompileError, Diagnostic
from .lockfile import LOCK, GitSource, Locked, read_lock, verify

MANIFEST = "rw.toml"

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_VERSION = re.compile(r"\d+\.\d+(\.\d+)?\Z")
# The characters git allows in a tag that are also harmless on a command line.
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./+-]*\Z")
_REV = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?\Z")
_URL = re.compile(r"(https|ssh|file)://[^\s\\'\"<>\x00-\x1f\x7f]+\Z")
_TOML_POS = re.compile(r" \(at line (\d+), column (\d+)\)\Z")


@dataclass
class Manifest:
    path: Path                   # the rw.toml file
    name: str
    # A directory for `path`, a GitSource for `git`.
    dependencies: dict[str, Union[Path, GitSource]] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)

    def error(self, key: str, message: str) -> CompileError:
        return _error(self.path, self.lines, key, message)

    @property
    def root(self) -> Path:
        return self.path.parent


@dataclass
class Package:
    """Modules that find each other by name: a project, a dependency, or the
    standard library (spec 106)."""

    name: str
    dirs: list[Path]                          # where its modules are; first match wins
    manifest: Optional[Path] = None
    dependencies: dict[str, "Package"] = field(default_factory=dict)

    def walk(self) -> "list[Package]":
        """This package and every package it needs, each once."""
        found = [self]
        for p in found:
            found += [d for d in p.dependencies.values() if not any(d is f for f in found)]
        return found


def find_manifest(directory: Path) -> Optional[Path]:
    """The nearest `rw.toml` in `directory` or above it."""
    start = Path(os.path.abspath(directory))
    for d in (start, *start.parents):
        if (d / MANIFEST).is_file():
            return directory / MANIFEST if d == start else _short(d / MANIFEST)
    return None


def load_package(entry_dir: Path, locate: Optional[Callable[[GitSource], Path]] = None) -> Package:
    """The package of an entry file in `entry_dir`, with its dependencies and
    theirs. `locate` gives the directory of a git dependency, or raises
    FetchError; by default it only looks at rw.lock and the cache, without the
    network. Raises CompileError when a manifest is not valid."""
    path = find_manifest(entry_dir)
    if path is None:
        return Package("", [entry_dir])
    top = load_manifest(path)
    package = Package(top.name, [entry_dir], path)
    if top.root.resolve() != entry_dir.resolve():
        package.dirs.append(top.root)
    if locate is None:
        locate = _from_cache(top.root / LOCK)
    # A directory reached twice, also through a cycle, is one package.
    loaded = {top.root.resolve(): package}
    # One version of each repository: what the project itself asks for, or else
    # what its dependencies agree on.
    chosen = {s.repository: s for s in top.dependencies.values() if isinstance(s, GitSource)}
    own = set(chosen)

    def add_dependencies(to: Package, manifest: Manifest, fetched: Optional[Path]) -> None:
        """`fetched` is the root of the git dependency the manifest is in."""
        for name, source in manifest.dependencies.items():
            inside = fetched
            if isinstance(source, GitSource):
                pick = chosen.setdefault(source.repository, source)
                if (pick.tag, pick.rev) != (source.tag, source.rev) and source.repository not in own:
                    raise manifest.error(name, f"dependency `{name}` needs {source}, but another one needs {pick}: "
                                               f"choose a version in {top.path}")
                try:
                    directory = inside = locate(pick)
                except FetchError as e:
                    raise manifest.error(name, f"dependency `{name}` {e}") from e
            else:
                directory = source
                if fetched is not None and not directory.resolve().is_relative_to(fetched.resolve()):
                    raise manifest.error(name, f"dependency `{name}`: a fetched package cannot use a path outside itself")
            key = directory.resolve()
            if key not in loaded:
                loaded[key] = Package(name, [directory])
                if (directory / MANIFEST).is_file():
                    loaded[key].manifest = directory / MANIFEST
                    add_dependencies(loaded[key], load_manifest(directory / MANIFEST), inside)
            to.dependencies[name] = loaded[key]

    add_dependencies(package, top, None)
    return package


class FetchError(Exception):
    """Why a git dependency is not available; follows "dependency `x`"."""


def _from_cache(lock: Path) -> Callable[[GitSource], Path]:
    entries: Optional[dict[GitSource, Locked]] = None

    def locate(source: GitSource) -> Path:
        nonlocal entries
        if entries is None:
            entries = read_lock(lock)
        entry = entries.get(source)
        problem = verify(entry) if entry else "is not in rw.lock; run `rwc fetch`"
        if entry is None or problem:
            raise FetchError(problem)
        return entry.directory

    return locate


def load_manifest(path: Path) -> Manifest:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise CompileError(Diagnostic(str(path), 1, 1, 1, f"cannot read {path}: {e}")) from e
    return parse_manifest(path, text)


def parse_manifest(path: Path, text: str) -> Manifest:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        pos = _TOML_POS.search(str(e))
        line, col = (int(pos[1]), int(pos[2])) if pos else (max(1, len(text.splitlines())), 1)
        raise CompileError(Diagnostic(str(path), line, col, 1, _TOML_POS.sub("", str(e)))) from e
    return _Reader(path, text).manifest(data)


class _Reader:
    def __init__(self, path: Path, text: str) -> None:
        self.path = path
        self.lines = text.splitlines()

    def manifest(self, data: dict[str, Any]) -> Manifest:
        self.known(data, ("package", "dependencies"), "")
        package = self.table(data, "package")
        if "name" not in package:
            self.fail("package", "rw.toml needs a [package] table with a `name`")
        self.known(package, ("name", "version", "rw"), "package.")
        name = self.string(package, "name", "package.")
        if not _NAME.match(name):
            self.fail("name", f"package name {name!r} must be letters, digits, `_`, and `-`, "
                              "and not start with a digit or `-`")
        if "version" in package:
            self.string(package, "version", "package.")
        if "rw" in package:
            self.compiler(self.string(package, "rw", "package."))
        found = Manifest(self.path, name, lines=self.lines)
        for dep, spec in self.table(data, "dependencies").items():
            found.dependencies[dep] = self.dependency(dep, spec)
        return found

    def dependency(self, name: str, spec: Any) -> Union[Path, GitSource]:
        if not _IDENT.match(name):
            self.fail(name, f"dependency name {name!r} must be letters, digits, and `_`, and not "
                            f"start with a digit, as `import {name}.module` uses it")
        if not isinstance(spec, dict) or ("path" in spec) == ("git" in spec):
            self.fail(name, f'dependency `{name}` must be written {name} = {{ path = "..." }} or '
                            f'{name} = {{ git = "https://...", tag = "..." }}')
        if "git" in spec:
            return self.git(name, spec)
        self.known(spec, ("path",), f"dependencies.{name}.", near=name)
        rel = self.string(spec, "path", f"dependencies.{name}.", near=name)
        directory = _short(Path(os.path.abspath(self.path.parent / rel)))
        if not directory.is_dir():
            self.fail(name, f"dependency `{name}`: {directory} is not a directory")
        return directory

    def git(self, name: str, spec: dict[str, Any]) -> GitSource:
        prefix = f"dependencies.{name}."
        self.known(spec, ("git", "tag", "rev"), prefix, near=name)
        if ("tag" in spec) == ("rev" in spec):
            self.fail(name, f"dependency `{name}` needs either a `tag` or a `rev`")
        values = {k: self.string(spec, k, prefix, near=name) for k in spec}
        source = GitSource(values["git"], values.get("tag", ""), values.get("rev", ""))
        problem = check_source(source)
        if problem:
            self.fail(name, f"dependency `{name}`: {problem}")
        return source

    def compiler(self, requirement: str) -> None:
        """Check `rw = ">=0.1.1, <0.3"` against this compiler."""
        terms = []
        for term in requirement.split(","):
            term = term.strip()
            op = next((o for o in (">=", "<") if term.startswith(o)), "")
            number = term[len(op):].strip()
            if not op or not _VERSION.match(number):
                self.fail("rw", f'package.rw must look like ">=0.1.1" or ">=0.1.1, <0.3", got {requirement!r}')
            terms.append((op, _version(number)))
        if not re.match(r"\d+\.\d+\.\d+", __version__) or "unknown" in __version__:
            return  # run from a source tree that is not installed
        here = _version(__version__)
        if not all(here >= v if op == ">=" else here < v for op, v in terms):
            self.fail("rw", f"this package needs rw {requirement}, but this is rwc {__version__}")

    def table(self, data: dict[str, Any], key: str) -> dict[str, Any]:
        value = data.get(key, {})
        if not isinstance(value, dict):
            self.fail(key, f"`{key}` must be a table")
        return value

    def string(self, data: dict[str, Any], key: str, prefix: str, near: str = "") -> str:
        value = data[key]
        if not isinstance(value, str) or not value:
            self.fail(near or key, f"`{prefix}{key}` must be a string that is not empty")
        return value

    def known(self, data: dict[str, Any], keys: tuple[str, ...], prefix: str, near: str = "") -> None:
        for key in data:
            if key not in keys:
                self.fail(near or key, f"unknown key `{prefix}{key}` (known: {', '.join(keys)})")

    def fail(self, key: str, message: str) -> NoReturn:
        raise _error(self.path, self.lines, key, message)


def check_source(source: GitSource) -> Optional[str]:
    """Why `source` is not acceptable, or None. Its parts become arguments of
    git commands and are written to rw.lock, which is usually public."""
    if not _URL.match(source.url):
        return f"{source.url!r} is not an https://, ssh://, or file:// URL"
    userinfo = source.url.split("://", 1)[1].split("/", 1)[0].rpartition("@")[0]
    if ":" in userinfo or (userinfo and source.url.startswith("https:")):
        return "the URL must not contain a user name or password; use a git credential helper"
    if source.tag and (not _TAG.match(source.tag) or ".." in source.tag):
        return f"{source.tag!r} is not a valid tag"
    if source.rev and not _REV.match(source.rev):
        return f"rev must be a full commit id, got {source.rev!r}"
    return None


def _error(path: Path, lines: list[str], key: str, message: str) -> CompileError:
    """tomllib gives no positions, so point at the first line that starts with
    `key` or is its table header."""
    at = re.compile(rf"""\s*\[*\s*(?:\w+\s*\.\s*)?["']?({re.escape(key)})(?![\w-])""")
    for n, line in enumerate(lines, 1):
        m = at.match(line)
        if m:
            return CompileError(Diagnostic(str(path), n, m.start(1) + 1, len(key), message))
    return CompileError(Diagnostic(str(path), 1, 1, 1, message))


def _version(text: str) -> tuple[int, ...]:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    assert m is not None
    return tuple(int(x or 0) for x in m.groups())


def _short(path: Path) -> Path:
    """Relative to the working directory when it is inside it, for messages."""
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path
