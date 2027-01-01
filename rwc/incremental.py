"""Incremental builds (spec 126): one object file per module, kept in the
user's cache and used again while nothing that went into it has changed.

What goes into the object of a module is its own source and the *interface* of
the modules it can see: everything in them but the bodies of ordinary
functions. So editing a body compiles one module again, and editing a signature
compiles also those that import it.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, is_dataclass
from functools import partial
from pathlib import Path

from . import __version__
from . import assembly
from . import ast_nodes as A
from .diagnostics import CompileError, Diagnostic, Label, deep_recursion, too_deep
from .irgen import generate_module
from .loader import LoadedProgram
from .resources import cache_dir
from .sema import SemaResult, analyze_program

# Objects that no build has used for this long are deleted.
_KEEP_DAYS = 14
_DAY = 24 * 60 * 60

# A module by its key; None is the entry module, as in Sema.
ModuleName = str | None

_PLACES = frozenset({"line", "col", "length", "variant_pos"})


def _dump(node: object, places: bool) -> Iterator[str]:
    """`node` as text that is the same only for the same node. Without
    `places`, where it is in the file does not count, and neither does the
    body of a function."""
    if isinstance(node, (list, tuple)):
        yield "["
        for x in node:
            yield from _dump(x, places)
        yield "]"
    elif is_dataclass(node):
        if isinstance(node, A.FuncDef):
            # Each user of a generic function compiles its own copy, with the
            # line numbers that its panics report.
            places = places or bool(node.type_params)
        yield f"({type(node).__name__}"
        for f in fields(node):
            if places or f.name not in _PLACES:
                value = getattr(node, f.name)
                if f.name == "body" and not places:
                    value = bool(value)
                yield from _dump(value, places)
        yield ")"
    else:
        yield f"{node!r},"


def interface(mod: A.Module) -> str:
    """A hash of what other modules can see of `mod`, which is fresh from the
    loader."""
    h = hashlib.sha256()
    for f in fields(A.Module):
        # The methods of a trait may have bodies that its impls copy.
        for part in _dump(getattr(mod, f.name), f.name == "traits"):
            h.update(part.encode())
        h.update(b"\n")
    return h.hexdigest()


def _compiler() -> str:
    """What identifies this compiler: another one may generate other code."""
    files = sorted(Path(__file__).parent.glob("*.py")) or [Path(sys.executable)]
    stats = [(f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in files]
    return f"{__version__} {stats}"


def _keys(program: LoadedProgram, options: list[object]) -> dict[ModuleName, str]:
    """The name of the object of each module."""
    modules: dict[ModuleName, A.Module] = {None: program.root}
    modules.update(program.modules)
    interfaces = {name: interface(mod) for name, mod in modules.items()}
    sees: dict[ModuleName, set[ModuleName]] = {}

    def visible(name: ModuleName) -> set[ModuleName]:
        """`name` and every module that it imports, or that those import."""
        if name not in sees:
            sees[name] = {name}.union(*(visible(imp.module) for imp in modules[name].imports))
        return sees[name]

    # An impl adds methods to a type everywhere, also where it is not imported.
    everywhere = {m for name, mod in modules.items() if mod.impls for m in visible(name)}
    base = [_compiler(), options]
    keys = {}
    for name in modules:
        path = program.paths[program.root_name if name is None else name]
        seen = sorted((m or "", program.paths[m or program.root_name], interfaces[m])
                      for m in visible(name) | everywhere)
        what = [base, name, path, program.files.get(path), program.texts[name], seen]
        keys[name] = hashlib.sha256(json.dumps(what).encode()).hexdigest()
    return keys


@dataclass
class _Cache:
    """`<key>.o` is the object of a module, `<key>.json` its warnings. The
    second is written last, and its time is that of the last use."""

    dir: Path

    def object(self, key: str) -> Path:
        return self.dir / f"{key}.o"

    def warnings(self, key: str) -> list[Diagnostic] | None:
        """Those of the module, or None if it is not in the cache."""
        meta = self.dir / f"{key}.json"
        try:
            found = [Diagnostic(**{**d, "labels": [Label(**x) for x in d["labels"]]})
                     for d in json.loads(meta.read_text(encoding="utf-8"))]
            if not self.object(key).is_file():
                return None
            os.utime(meta)
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return found

    def add(self, key: str, warnings: list[Diagnostic], compile_to: Callable[[Path], None]) -> None:
        # Another rwc may be doing the same: write elsewhere, then rename.
        with tempfile.TemporaryDirectory(dir=self.dir) as td:
            obj, meta = Path(td) / "o", Path(td) / "json"
            compile_to(obj)
            meta.write_text(json.dumps([asdict(w) for w in warnings]), encoding="utf-8")
            os.replace(obj, self.object(key))
            os.replace(meta, self.dir / f"{key}.json")

    def clean(self) -> None:
        """Once a day, delete what was not used lately."""
        stamp, now = self.dir / "cleaned", time.time()
        try:
            if now - stamp.stat().st_mtime < _DAY:
                return
        except OSError:
            pass
        stamp.touch()
        kept = set()
        for meta in self.dir.glob("*.json"):
            try:
                if now - meta.stat().st_mtime > _KEEP_DAYS * _DAY:
                    meta.unlink()
                else:
                    kept.add(meta.stem)
            except OSError:
                pass   # another rwc was first
        for obj in self.dir.glob("*.o"):
            # A new object is there for a moment before its .json.
            if obj.stem not in kept and now - obj.stat().st_mtime > _DAY:
                obj.unlink(missing_ok=True)


def _by_module(program: LoadedProgram, sema: SemaResult) -> dict[ModuleName, list[Diagnostic]]:
    """The warnings about each module."""
    owner: dict[str, ModuleName] = {}
    for name in (None, *program.modules):
        path = program.paths[program.root_name if name is None else name]
        owner.update(dict.fromkeys(program.files.get(path, [path]), name))
    found: dict[ModuleName, list[Diagnostic]] = {}
    for w in sema.warnings:
        found.setdefault(owner[w.file], []).append(w)
    return found


def build_objects(
    program: LoadedProgram,
    filename: str,
    *,
    clang: str,
    triple: str,
    level: int,
    checked: bool,
    debug: str | None,
    on_warnings: Callable[[list[Diagnostic]], None],
) -> list[Path]:
    """The object files of the modules of `program`, compiling those that are
    not in the cache. The bodies of the others are not checked again."""
    cache = _Cache(cache_dir() / "build")
    cache.dir.mkdir(parents=True, exist_ok=True)
    cache.clean()
    with deep_recursion(lambda: too_deep(filename)):
        keys = _keys(program, [triple, level, checked, debug, debug and os.getcwd()])
    known = {name: w for name, key in keys.items() if (w := cache.warnings(key)) is not None}
    sema = analyze_program(program, filename=filename, checked_before=known)
    on_warnings(sema.warnings)
    warnings = _by_module(program, sema)
    assembly.verify(program, sema, clang, triple, [])

    def compile_ir(text: str, out: Path) -> None:
        cmd = [clang, "-c", f"-O{level}", *(["-g"] if debug else []), "-x", "ir", "-", "-o", str(out)]
        proc = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8")
        if proc.returncode != 0:
            raise CompileError(Diagnostic(filename, 1, 1, 1, f"clang failed: {proc.stderr.strip()}"))

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        jobs = []
        for name, key in keys.items():
            if name in known:
                continue
            llmod = generate_module(program, sema, name, checked, debug, triple)
            llmod.triple = triple
            jobs.append(pool.submit(cache.add, key, warnings.get(name, []), partial(compile_ir, str(llmod))))
        for job in jobs:
            job.result()
    return [cache.object(key) for key in keys.values()]
