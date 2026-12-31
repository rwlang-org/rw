"""`rw.lock` and the cache of fetched packages (spec 107)."""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .diagnostics import CompileError, Diagnostic
from .resources import cache_dir

LOCK = "rw.lock"

_HEADER = "# Written by rwc. Commit it, and do not edit it.\nversion = 1\n"
_COMMIT = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?\Z")
_HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class GitSource:
    """What a manifest asks for: exactly one of `tag` and `rev` is set."""

    url: str
    tag: str = ""
    rev: str = ""

    @property
    def repository(self) -> str:
        """The URL without the parts that do not matter, to compare sources."""
        return self.url.rstrip("/").removesuffix(".git")

    def __str__(self) -> str:
        return f"{self.url} {f'tag {self.tag}' if self.tag else f'rev {self.rev}'}"


@dataclass(frozen=True)
class Locked:
    """What a source was resolved to."""

    source: GitSource
    commit: str
    hash: str          # of the files that were kept, see tree_hash()

    @property
    def directory(self) -> Path:
        repository = hashlib.sha256(self.source.repository.encode()).hexdigest()[:16]
        return cache_dir() / "packages" / f"{repository}-{self.commit}"


def read_lock(path: Path) -> dict[GitSource, Locked]:
    """The entries of a lock file; none when it does not exist."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        raise _bad(path, str(e)) from e
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise _bad(path, str(e)) from e
    if data.get("version") != 1:
        raise _bad(path, f"version {data.get('version')!r} is not supported by this rwc")
    found = {}
    packages = data.get("package", [])
    for p in packages if isinstance(packages, list) else [None]:
        if not isinstance(p, dict) or not all(isinstance(v, str) for v in p.values()):
            raise _bad(path, "not a list of packages")
        source = GitSource(p.get("git", ""), p.get("tag", ""), p.get("rev", ""))
        entry = Locked(source, p.get("commit", ""), p.get("hash", ""))
        if not _COMMIT.match(entry.commit) or not _HASH.match(entry.hash):
            raise _bad(path, f"no valid commit and hash for {source}")
        found[source] = entry
    return found


def write_lock(entries: list[Locked]) -> str:
    text = _HEADER
    for e in sorted(entries, key=lambda e: (e.source.url, e.source.tag, e.source.rev)):
        ref = ("tag", e.source.tag) if e.source.tag else ("rev", e.source.rev)
        text += "\n[[package]]\n"
        for key, value in (("git", e.source.url), ref, ("commit", e.commit), ("hash", e.hash)):
            text += f"{key} = {toml_string(value)}\n"
    return text


def toml_string(s: str) -> str:
    escaped = s.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\u{ord(m[0]):04x}", escaped) + '"'


def tree_hash(files: dict[str, bytes]) -> str:
    """One hash for a set of files (path with `/` -> contents)."""
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(f"{len(name.encode())} {len(files[name])}\n".encode())
        h.update(name.encode() + files[name])
    return "sha256:" + h.hexdigest()


def verify(entry: Locked) -> Optional[str]:
    """Why the cached copy of `entry` cannot be used, or None."""
    if not entry.directory.is_dir():
        return "is not fetched; run `rwc fetch`"
    files = {p.relative_to(entry.directory).as_posix(): p.read_bytes()
             for p in entry.directory.rglob("*") if p.is_file()}
    if tree_hash(files) != entry.hash:
        return f"does not match rw.lock: {entry.directory} was changed, or rw.lock was"
    return None


def _bad(path: Path, message: str) -> CompileError:
    return CompileError(Diagnostic(str(path), 1, 1, 1, f"cannot use {path.name}: {message}"))
