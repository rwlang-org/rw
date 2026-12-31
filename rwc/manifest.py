"""The project manifest `rw.toml`, and where `import` looks (spec 105)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, Optional

from . import __version__
from .diagnostics import CompileError, Diagnostic

MANIFEST = "rw.toml"

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")
_VERSION = re.compile(r"\d+\.\d+(\.\d+)?\Z")
_TOML_POS = re.compile(r" \(at line (\d+), column (\d+)\)\Z")


@dataclass
class Manifest:
    path: Path                   # the rw.toml file
    name: str
    dependencies: dict[str, Path] = field(default_factory=dict)

    @property
    def root(self) -> Path:
        return self.path.parent


@dataclass
class SearchPath:
    """Directories searched for a module, before the standard library."""

    local: list[Path]                                                 # first match wins
    dependencies: list[tuple[str, Path]] = field(default_factory=list)  # (name, root)
    manifests: list[Path] = field(default_factory=list)               # every rw.toml read


def find_manifest(directory: Path) -> Optional[Path]:
    """The nearest `rw.toml` in `directory` or above it."""
    start = Path(os.path.abspath(directory))
    for d in (start, *start.parents):
        if (d / MANIFEST).is_file():
            return directory / MANIFEST if d == start else _short(d / MANIFEST)
    return None


def search_path(entry_dir: Path) -> SearchPath:
    """Where the modules of a program whose entry file is in `entry_dir` come
    from. Raises CompileError when a manifest is not valid."""
    found = SearchPath([entry_dir])
    path = find_manifest(entry_dir)
    if path is None:
        return found
    root = load_manifest(path)
    found.manifests.append(path)
    if root.root.resolve() != entry_dir.resolve():
        found.local.append(root.root)
    # Breadth first, so direct dependencies come before theirs. A directory
    # reached twice, also through a cycle, counts once.
    seen = {root.root.resolve()}
    queue = [root]
    while queue:
        for name, directory in queue.pop(0).dependencies.items():
            if directory.resolve() in seen:
                continue
            seen.add(directory.resolve())
            found.dependencies.append((name, directory))
            if (directory / MANIFEST).is_file():
                queue.append(load_manifest(directory / MANIFEST))
                found.manifests.append(directory / MANIFEST)
    return found


def load_manifest(path: Path) -> Manifest:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise CompileError(Diagnostic(str(path), 1, 1, 1, f"cannot read {path}: {e}")) from e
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
        found = Manifest(self.path, name)
        for dep, spec in self.table(data, "dependencies").items():
            found.dependencies[dep] = self.dependency(dep, spec)
        return found

    def dependency(self, name: str, spec: Any) -> Path:
        if not _NAME.match(name):
            self.fail(name, f"dependency name {name!r} must be letters, digits, `_`, and `-`, "
                            "and not start with a digit or `-`")
        if not isinstance(spec, dict) or "path" not in spec:
            self.fail(name, f'dependency `{name}` must be written {name} = {{ path = "..." }}')
        self.known(spec, ("path",), f"dependencies.{name}.", near=name)
        rel = self.string(spec, "path", f"dependencies.{name}.", near=name)
        directory = _short(Path(os.path.abspath(self.path.parent / rel)))
        if not directory.is_dir():
            self.fail(name, f"dependency `{name}`: {directory} is not a directory")
        return directory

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
        """tomllib gives no positions, so point at the first line that starts
        with `key` or is its table header."""
        at = re.compile(rf"""\s*\[*\s*(?:\w+\s*\.\s*)?["']?({re.escape(key)})(?![\w-])""")
        for n, line in enumerate(self.lines, 1):
            m = at.match(line)
            if m:
                raise CompileError(Diagnostic(str(self.path), n, m.start(1) + 1, len(key), message))
        raise CompileError(Diagnostic(str(self.path), 1, 1, 1, message))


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
