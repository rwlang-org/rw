"""`rwc add`, `rwc remove`, and `rwc fetch`: dependencies from git (spec 107).

Nothing from a fetched repository is run: files are read out of git's object
store, without a checkout, so its hooks, filters, and submodules do not matter.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from .lockfile import LOCK, GitSource, Locked, read_lock, toml_string, tree_hash, verify, write_lock
from .manifest import MANIFEST, FetchError, check_source, find_manifest, load_manifest, load_package, parse_manifest
from .resources import cache_dir

MAX_FILE = 4 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
GIT_TIMEOUT = 300

_KEEP = re.compile(r"(LICEN[CS]E|COPYING|NOTICE)([.-].*)?\Z")
_RELEASE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)\Z")


class PackageError(Exception):
    """A message for the user."""


# --- git ---

def _git(*args: str, cwd: Optional[Path] = None, stdin: Optional[bytes] = None) -> bytes:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY")}
    # Fail instead of asking for a password, and refuse protocols that run commands.
    env |= {"GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https:ssh:file", "LC_ALL": "C"}
    env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
    try:
        r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, timeout=GIT_TIMEOUT,
                           **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
    except FileNotFoundError:
        raise FetchError("needs `git`, which was not found on PATH") from None
    except subprocess.TimeoutExpired:
        raise FetchError(f"cannot be fetched: git took more than {GIT_TIMEOUT} s") from None
    if r.returncode != 0:
        lines = r.stderr.decode(errors="replace").strip().splitlines() or [f"git failed with status {r.returncode}"]
        raise FetchError(f"cannot be fetched: {lines[-1]}")
    return r.stdout


def _kept(path: str) -> bool:
    p = PurePosixPath(path)
    return p.suffix == ".rw" or p.name == MANIFEST or bool(len(p.parts) == 1 and _KEEP.match(p.name))


def _read_tree(repo: Path, commit: str) -> dict[str, bytes]:
    """The regular files of `commit` that a build can use, and its license."""
    wanted: list[tuple[str, str]] = []
    total = 0
    for item in _git("ls-tree", "-r", "-l", "-z", commit, cwd=repo).split(b"\0"):
        if not item:
            continue
        meta, _, raw = item.partition(b"\t")
        mode, _, oid, size = meta.decode().split()
        try:
            path = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not mode.startswith("100") or not _kept(path):   # not links and submodules
            continue
        parts = path.split("/")
        if any(p in ("", ".", "..") or p.lower() == ".git" for p in parts) or re.search(r"[\\:\x00-\x1f]", path):
            raise FetchError(f"has a file with an unsafe name: {path!r}")
        total += int(size)
        if int(size) > MAX_FILE or total > MAX_TOTAL:
            raise FetchError(f"is too large: {path}")
        wanted.append((path, oid))
    out = _git("cat-file", "--batch", cwd=repo, stdin="".join(f"{oid}\n" for _, oid in wanted).encode())
    files, at = {}, 0
    for path, _ in wanted:
        end = out.index(b"\n", at)
        size_ = int(out[at:end].split()[2])
        files[path] = out[end + 1:end + 1 + size_]
        at = end + 1 + size_ + 1
    if len({p.lower() for p in files}) != len(files):
        raise FetchError("has files whose names differ only in case")
    return files


def fetch_source(source: GitSource, locked: Optional[Locked] = None) -> Locked:
    """Download `source` to the cache. With `locked`, exactly that commit, and
    the contents must match its hash."""
    packages = cache_dir() / "packages"
    packages.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=packages, prefix=".tmp-") as td:
        repo, tree = Path(td) / "repo", Path(td) / "tree"
        _git("init", "-q", "--bare", "--template=", str(repo))
        want = locked.commit if locked else (f"refs/tags/{source.tag}" if source.tag else source.rev)
        _git("fetch", "-q", "--depth=1", "--no-tags", "--no-recurse-submodules", "--end-of-options",
             source.url, want, cwd=repo)
        commit = _git("rev-parse", "--verify", "--end-of-options", "FETCH_HEAD^{commit}", cwd=repo).decode().strip()
        files = _read_tree(repo, commit)
        entry = Locked(source, commit, tree_hash(files))
        if locked and entry != locked:
            raise FetchError(f"does not match rw.lock: got commit {entry.commit} with {entry.hash}")
        for name, data in files.items():
            p = tree / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        tree.mkdir(exist_ok=True)
        if verify(entry) is not None:
            # Missing, or changed since: replace it. Another rwc may do the same.
            shutil.rmtree(entry.directory, ignore_errors=True)
            try:
                tree.rename(entry.directory)
            except OSError:
                if verify(entry) is not None:
                    raise
    return entry


def newest_release(url: str) -> Optional[str]:
    """The tag with the highest X.Y.Z, or None."""
    tags = [line.rsplit("refs/tags/", 1)[-1]
            for line in _git("ls-remote", "--tags", "--refs", "--end-of-options", url).decode(errors="replace").splitlines()]
    found = [(tuple(map(int, m.groups())), t) for t in tags if (m := _RELEASE.match(t))]
    return max(found)[1] if found else None


def head_commit(url: str) -> str:
    out = _git("ls-remote", "--end-of-options", url, "HEAD").decode().split()
    if not out:
        raise FetchError("has no commits")
    return out[0]


# --- the project ---

def _project(directory: Path) -> Path:
    path = find_manifest(directory)
    if path is None:
        raise PackageError(f"no {MANIFEST} in {Path(os.path.abspath(directory))} or above it")
    return path


def _resolve(manifest: Path) -> list[Locked]:
    """Fetch whatever the project needs and is not cached. Versions that are in
    rw.lock are kept."""
    lock = read_lock(manifest.with_name(LOCK))
    used: dict[GitSource, Locked] = {}

    def locate(source: GitSource) -> Path:
        if source not in used:
            entry = lock.get(source)
            if entry is None or verify(entry) is not None:
                print(f"fetching {source}")
                entry = fetch_source(source, entry)
            used[source] = entry
        return used[source].directory

    load_package(manifest.parent, locate)
    return list(used.values())


def fetch(directory: Path, locked: bool = False) -> None:
    """Make every git dependency available, and rw.lock match rw.toml. With
    `locked`, fail when rw.lock would change."""
    manifest = _project(directory)
    path = manifest.with_name(LOCK)
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if locked:
        known = read_lock(path)

        def locate(source: GitSource) -> Path:
            if source not in known:
                raise FetchError("is not in rw.lock, and --locked does not allow changing it")
            entry = known[source]
            if verify(entry) is not None:
                fetch_source(source, entry)
            return entry.directory
        load_package(manifest.parent, locate)
        return
    entries = _resolve(manifest)
    text = write_lock(entries)
    if text != old and (entries or old is not None):
        _write(path, text)


def add(directory: Path, url: str, tag: str = "", rev: str = "", name: str = "") -> tuple[str, GitSource]:
    """Add or change the git dependency `url`."""
    manifest = _project(directory)
    problem = check_source(GitSource(url, tag, rev))
    if problem:
        raise PackageError(problem)
    if not tag and not rev:
        tag = newest_release(url) or ""
        rev = "" if tag else head_commit(url)
    source = GitSource(url, tag, rev)
    problem = check_source(source)
    if problem:
        raise PackageError(problem)
    entry = fetch_source(source, read_lock(manifest.with_name(LOCK)).get(source))
    if not name:
        inner = entry.directory / MANIFEST
        raw = load_manifest(inner).name if inner.is_file() else source.repository.rsplit("/", 1)[-1]
        name = re.sub(r"\W", "_", raw, flags=re.ASCII)
    key = "tag" if tag else "rev"
    line = f"{name} = {{ git = {toml_string(url)}, {key} = {toml_string(tag or rev)} }}"
    _edit(manifest, name, line)
    return name, source


def remove(directory: Path, name: str) -> None:
    manifest = _project(directory)
    if name not in load_manifest(manifest).dependencies:
        raise PackageError(f"no dependency `{name}` in {manifest}")
    _edit(manifest, name, None)


def _edit(path: Path, name: str, line: Optional[str]) -> None:
    """Set or remove a dependency in the manifest, keeping the rest as it is
    written, and update rw.lock. When anything fails, both stay unchanged."""
    old = path.read_text(encoding="utf-8")
    text = edit_dependency(old, name, line)
    parse_manifest(path, text)
    _write(path, text)
    try:
        fetch(path.parent)
    except BaseException:
        _write(path, old)
        raise


def edit_dependency(text: str, name: str, line: Optional[str]) -> str:
    expected: dict[str, Any] = tomllib.loads(text)
    deps = expected.setdefault("dependencies", {})
    replace = name in deps
    if line is None:
        del deps[name]
    else:
        deps[name] = tomllib.loads(line)[name]
    lines = text.splitlines()
    key = rf"""["']?{re.escape(name)}["']?"""
    section, out, done = "", [], False
    skipping = False
    for old in lines:
        header = re.match(r"\s*\[\s*([^\]]+?)\s*\]", old)
        if header:
            section = header[1]
            skipping = bool(re.fullmatch(rf"dependencies\s*\.\s*{key}", section))
        if skipping:
            continue
        if section == "dependencies" and re.match(rf"\s*{key}\s*=", old):
            if line is not None:
                out.append(line)
                done = True
            continue
        out.append(old)
    if line is not None and not done:
        at = next((i for i, s in enumerate(out) if re.match(r"\s*\[\s*dependencies\s*\]", s)), None)
        if at is None:
            out += ([""] if out and out[-1].strip() else []) + ["[dependencies]", line]
        else:
            end = at + 1
            while end < len(out) and not re.match(r"\s*\[", out[end]):
                end += 1
            while not out[end - 1].strip():
                end -= 1
            out.insert(end, line)
    result = "\n".join(out).rstrip("\n") + "\n"
    try:
        same = tomllib.loads(result) == expected or (not deps and tomllib.loads(result) == {
            k: v for k, v in expected.items() if k != "dependencies"})
    except tomllib.TOMLDecodeError:
        same = False
    if not same:
        what = "remove" if line is None else "change" if replace else "add"
        raise PackageError(f"cannot {what} `{name}` in {MANIFEST} automatically; edit it by hand, then run `rwc fetch`")
    return result


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)

