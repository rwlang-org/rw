"""Module loader: resolves `import` statements into a program graph.

The entry `.rw` file may `import foo`, which is resolved to `foo.rw` in the
*same directory* as the entry file (spec 17), in the project's root when there
is an `rw.toml` (spec 105), or else in the bundled standard library in
`<repo>/stdlib/` (spec 54). `import dep.foo` is in a dependency (spec 106).
Instead of a file, `foo` can be a directory whose files make up one module
(spec 117).
Imported modules may themselves import (transitive imports). Import cycles
are detected and reported as errors.

Each module is tokenized, parsed, and desugared independently. ASTs are NOT
merged: Sema builds a namespaced function table keyed by `(module, name)` and
resolves qualified calls against it. The loader's job is purely to discover
and parse the reachable modules.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Dict, Iterator, List, Mapping, Optional, Tuple

from . import ast_nodes as A
from .desugar import desugar_module
from .diagnostics import CompileError, Diagnostic, deep_recursion, did_you_mean, too_deep
from .lexer import LexerError, tokenize
from .manifest import MANIFEST, Package, load_package
from .parser import ParserError, parse
from .resources import rw_home

# The files of a directory module are parsed into one module. Line numbers keep
# them apart: line n of file i is i * _FILE_LINES + n.
_FILE_LINES = 1_000_000



def line_base(i: int) -> int:
    """What is added to the line numbers of file `i` of a directory module."""
    return i * _FILE_LINES


# The text of files that differs from what is on disk, by resolved path: what
# an editor has not saved (spec 121).
Sources = Mapping[Path, str]


def read_source(path: Path, sources: Optional[Sources] = None) -> str:
    if sources and (text := sources.get(path.resolve())) is not None:
        return text
    return path.read_text(encoding="utf-8")


@dataclass
class LoadedProgram:
    """The entry module plus every module reachable via imports."""

    root: A.Module
    root_name: str
    # Imported modules by their module name (the `foo` in `import foo`).
    # The root module is NOT included here.
    modules: Dict[str, A.Module] = field(default_factory=dict)
    # File or directory path per module, keyed by module name (root included
    # under root_name), so diagnostics raised while checking an imported module
    # can name the right file.
    paths: Dict[str, str] = field(default_factory=dict)
    # The files of each directory module, by the path of the directory.
    files: Dict[str, List[str]] = field(default_factory=dict)
    # The source of each module, by its key or None for the root: one text, or
    # one for each file of a directory module.
    texts: Dict[Optional[str], List[str]] = field(default_factory=dict)

    def locate(self, path: str, line: int) -> Tuple[str, int]:
        """The file and the line in it that `line` of the module at `path` is."""
        if path not in self.files:
            return path, line
        return self.files[path][line // _FILE_LINES], line % _FILE_LINES

    def relocate(self, d: Diagnostic) -> Diagnostic:
        file, line = self.locate(d.file, d.line)
        labels = []
        for label in d.labels:
            at = self.locate(label.file, label.line)
            labels.append(replace(label, file=at[0], line=at[1]))
        return replace(d, file=file, line=line, labels=labels)

    @contextmanager
    def locating_errors(self) -> Iterator[None]:
        """Errors raised in the block name the files of directory modules."""
        try:
            yield
        except CompileError as e:
            raise CompileError(*map(self.relocate, e.diagnostics), truncated=e.truncated) from e


def is_test_file(p: Path) -> bool:
    return p.suffix == ".rw" and (p.name.startswith("test_") or p.stem.endswith("_test"))


def _parse_module(source: str, filename: str, base: int = 0) -> A.Module:
    """Tokenize, parse, and desugar a single source string into a Module.
    `base` is added to its line numbers, but not to those of errors."""
    try:
        with deep_recursion(lambda: too_deep(filename)):
            return desugar_module(parse(tokenize(source, filename, base + 1)))
    except LexerError as e:
        raise CompileError(Diagnostic(filename, e.line - base, e.col, e.length, e.message)) from e
    except ParserError as e:
        raise CompileError(Diagnostic(filename, e.line - base, e.col, e.length, e.message)) from e


def module_files(path: Path) -> List[Path]:
    """The files of the directory module at `path`; none if it is not one."""
    if not path.is_dir() or (path / MANIFEST).exists():
        return []
    return sorted(p for p in path.glob("*.rw") if p.is_file() and not is_test_file(p))


def directory_module_of(file: Path, sources: Optional[Sources] = None) -> Optional[Path]:
    """The directory module that `file` seems to be a part of, for `rwc check`.
    Nothing marks one, so go by what it cannot do without: a definition with
    `pub`, no `main`, no import of its own files, and a name."""
    files = module_files(file.parent)
    if file not in files or not file.parent.resolve().name.isidentifier():
        return None
    try:
        parts = [_parse_module(read_source(f, sources), str(f)) for f in files]
    except (CompileError, OSError, UnicodeDecodeError):
        return None   # checking the files one by one reports it
    own = {f.stem for f in files}
    if not any(p.public for p in parts) or any(
            _find_main(p) or any(i.package is None and i.module in own for i in p.imports) for p in parts):
        return None
    return file.parent


def _load_directory(files: List[Path], texts: List[str]) -> A.Module:
    """Parse the files of a directory module into one (spec 117)."""
    parts = [_parse_module(text, str(path), line_base(i))
             for i, (path, text) in enumerate(zip(files, texts, strict=True))]
    return merge_modules(parts, sealed=True)


def merge_modules(parts: List[A.Module], sealed: bool) -> A.Module:
    mod = A.Module(sealed=sealed)
    for part in parts:
        for f in fields(A.Module):
            if isinstance(items := getattr(part, f.name), list):
                getattr(mod, f.name).extend(items)
    # Several files can import the same thing.
    seen: set = set()
    imports = []
    for imp in mod.imports:
        if imp.names is not None:
            wanted = [n for n in imp.names if (imp.package, imp.module, n) not in seen]
            seen.update((imp.package, imp.module, n) for n in wanted)
            imp.names = wanted
            if wanted:
                imports.append(imp)
        elif (imp.package, imp.module, imp.alias or imp.name, None) not in seen:
            seen.add((imp.package, imp.module, imp.alias or imp.name, None))
            imports.append(imp)
    mod.imports = imports
    _sort_aliases(mod)
    return mod


def _sort_aliases(mod: A.Module) -> None:
    """Put each type alias after those it is made of: within a file they are
    in that order, but the order of the files means nothing."""
    by_name = {a.name: a for a in mod.type_aliases}
    done: List[A.TypeAlias] = []
    entered: set = set()

    def names(node: object) -> Iterator[str]:
        if isinstance(node, A.TypeName) and node.module is None:
            yield node.name
        if isinstance(node, (list, tuple)):
            for x in node:
                yield from names(x)
        elif is_dataclass(node):
            for f in fields(node):
                yield from names(getattr(node, f.name))

    def visit(alias: A.TypeAlias) -> None:
        if id(alias) in entered:
            return
        entered.add(id(alias))
        for n in names(alias.target):
            if n in by_name:
                visit(by_name[n])
        done.append(alias)

    for a in mod.type_aliases:
        visit(a)
    mod.type_aliases = done


def _find_main(mod: A.Module) -> Optional[A.FuncDef]:
    return next((fn for fn in mod.functions if fn.name == "main"), None)


def stdlib_dir() -> Path:
    """The bundled standard library (`stdlib/` beside `runtime/`, see
    rwc/resources.py). `RW_STDLIB` overrides it."""
    env = os.environ.get("RW_STDLIB")
    if env:
        return Path(env)
    return rw_home() / "stdlib"


def load_program(root_source: str, root_filename: str, sources: Optional[Sources] = None,
                 root: Optional[A.Module] = None, root_files: Optional[List[str]] = None) -> LoadedProgram:
    """Load the entry module and all transitively imported modules.

    `import foo` is a module of the importing file's own package or of the
    standard library; `import dep.foo` is a module of a dependency (specs 105
    and 106). Raises CompileError on a
    missing module, an import cycle, or a `main` defined in an imported module.
    The files in `sources` are not read from disk. `root` is the entry module
    if it was parsed already, from `root_files`.
    """
    root_path = Path(root_filename)
    root_name = root_path.stem
    std = Package("std", [stdlib_dir()])
    if root_path.parent.resolve() == stdlib_dir().resolve():
        package = std
    else:
        package = load_package(root_path.parent)

    if root is None:
        root = _parse_module(root_source, root_filename)

    program = LoadedProgram(root=root, root_name=root_name)
    program.paths[root_name] = root_filename
    program.texts[None] = [root_source]
    if root_files is not None:
        program.files[root_filename] = root_files

    # A module is identified by its file or directory. Its key is its name, or
    # "<package>/<name>" when another file already has that name.
    entry_file = Path(os.path.abspath(root_filename)).resolve()
    keys: Dict[Path, str] = {entry_file: root_name}

    def key_for(name: str, owner: Package) -> str:
        key, n = name, 1
        while key in program.paths:
            key = f"{owner.name}/{name}" if n == 1 else f"{owner.name}{n}/{name}"
            n += 1
        return key

    def find(imp: A.Import, owner: Package, filename: str) -> "tuple[Path, Package]":
        """The file or directory `imp` means in a module of `owner`, and its package."""
        name = f"{imp.module}.rw"
        written = f"{imp.package}.{imp.module}" if imp.package else imp.module

        def fail(message: str, hint: Optional[str]) -> CompileError:
            return CompileError(Diagnostic(
                filename, imp.line, imp.col, max(1, len(written)), message, help=hint))

        if imp.package is not None:
            dep = owner.dependencies.get(imp.package)
            if dep is None:
                where = owner.manifest or "a missing rw.toml"
                raise fail(f"no dependency `{imp.package}` in {where}",
                           did_you_mean(imp.package, owner.dependencies))
            # The last directory is the package's root (the first can be the entry's).
            places = [(dep.dirs[-1] / name, dep)]
        else:
            places = [(d / name, owner) for d in owner.dirs]
            if owner is not std:
                places += [(d / name, std) for d in std.dirs]
        for path, pkg in places:
            is_file = path.is_file() or path.resolve() == entry_file
            directory = path.with_suffix("")
            if module_files(directory):
                if is_file:
                    raise fail(f"module '{written}' is both {path} and the directory {directory}", "rename one of them")
                return directory, pkg
            if is_file:
                return path, pkg
        if imp.package is None and filename in program.files and (Path(filename) / name).is_file():
            raise fail(f"`{name}` is a file of the same module", "remove the import; its names are visible here")
        *init, last = [str(p) for p, _ in places]
        looked = f"{', '.join(init)} and {last}" if init else last
        others = [n for n, d in owner.dependencies.items() if (d.dirs[-1] / name).is_file() or module_files(d.dirs[-1] / imp.module)]
        raise fail(f"cannot find module '{written}' (looked for {looked})",
                   f"it is in a dependency: `import {others[0]}.{imp.module}`" if others and not imp.package else None)

    def visit(mod: A.Module, owner: Package, filename: str, stack: List[str]) -> None:
        for imp in mod.imports:
            path, pkg = find(imp, owner, filename)
            written = imp.module
            key = keys.get(path.resolve())
            if key is not None and key in stack:
                chain = " -> ".join(stack + [key])
                raise CompileError(Diagnostic(
                    filename, imp.line, imp.col, max(1, len(written)),
                    f"import cycle detected: {chain}",
                ))
            if key is not None:
                imp.module = key
                continue  # already parsed via another import
            files = module_files(path)
            if files:
                program.files[str(path)] = [str(f) for f in files]
                texts = [read_source(f, sources) for f in files]
                target = _load_directory(files, texts)
            else:
                texts = [read_source(path, sources)]
                target = _parse_module(texts[0], str(path))
                # `rwc test` imports the test files, whose tests need no `pub`.
                target.sealed = bool(target.public) and not is_test_file(path)

            target_main = _find_main(target)
            if target_main is not None:
                raise CompileError(Diagnostic(
                    str(path), target_main.line, target_main.col, len("main"),
                    f"imported module '{written}' must not define 'main'",
                ))

            key = imp.module = keys[path.resolve()] = key_for(written, pkg)
            program.modules[key] = target
            program.paths[key] = str(path)
            program.texts[key] = texts
            visit(target, pkg, str(path), stack + [key])

    with program.locating_errors():
        visit(root, package, root_filename, [root_name])
    return program
