"""Module loader: resolves `import` statements into a program graph.

The entry `.rw` file may `import foo`, which is resolved to `foo.rw` in the
*same directory* as the entry file (spec 17), in the project's root when there
is an `rw.toml` (spec 105), or else in the bundled standard library in
`<repo>/stdlib/` (spec 54). `import dep.foo` is in a dependency (spec 106).
Imported modules may themselves import (transitive imports). Import cycles
are detected and reported as errors.

Each module is tokenized, parsed, and desugared independently. ASTs are NOT
merged: Sema builds a namespaced function table keyed by `(module, name)` and
resolves qualified calls against it. The loader's job is purely to discover
and parse the reachable modules.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import ast_nodes as A
from .desugar import desugar_module
from .diagnostics import CompileError, Diagnostic, deep_recursion, did_you_mean, too_deep
from .lexer import LexerError, tokenize
from .manifest import Package, load_package
from .parser import ParserError, parse
from .resources import rw_home


@dataclass
class LoadedProgram:
    """The entry module plus every module reachable via imports."""

    root: A.Module
    root_name: str
    # Imported modules by their module name (the `foo` in `import foo`).
    # The root module is NOT included here.
    modules: Dict[str, A.Module] = field(default_factory=dict)
    # Source text per module, keyed by module name (root included under
    # root_name), for diagnostics that need to render a snippet.
    sources: Dict[str, str] = field(default_factory=dict)
    # File path per module, keyed like `sources`, so diagnostics raised while
    # checking an imported module can name the right file.
    paths: Dict[str, str] = field(default_factory=dict)


def _parse_module(source: str, filename: str) -> A.Module:
    """Tokenize, parse, and desugar a single source string into a Module."""
    try:
        with deep_recursion(lambda: too_deep(filename)):
            return desugar_module(parse(tokenize(source, filename=filename)))
    except LexerError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e
    except ParserError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e


def _find_main(mod: A.Module) -> Optional[A.FuncDef]:
    return next((fn for fn in mod.functions if fn.name == "main"), None)


def stdlib_dir() -> Path:
    """The bundled standard library (`stdlib/` beside `runtime/`, see
    rwc/resources.py). `RW_STDLIB` overrides it."""
    env = os.environ.get("RW_STDLIB")
    if env:
        return Path(env)
    return rw_home() / "stdlib"


def load_program(root_source: str, root_filename: str) -> LoadedProgram:
    """Load the entry module and all transitively imported modules.

    `import foo` is a module of the importing file's own package or of the
    standard library; `import dep.foo` is a module of a dependency (specs 105
    and 106). Raises CompileError on a
    missing module, an import cycle, or a `main` defined in an imported module.
    """
    root_path = Path(root_filename)
    root_name = root_path.stem
    std = Package("std", [stdlib_dir()])
    if root_path.parent.resolve() == stdlib_dir().resolve():
        package = std
    else:
        package = load_package(root_path.parent)

    root = _parse_module(root_source, root_filename)

    program = LoadedProgram(root=root, root_name=root_name)
    program.sources[root_name] = root_source
    program.paths[root_name] = root_filename

    # A module is identified by its file. Its key is its name, or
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
        """The file `imp` means in a module of `owner`, and its package."""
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
            if path.is_file() or path.resolve() == entry_file:
                return path, pkg
        *init, last = [str(p) for p, _ in places]
        looked = f"{', '.join(init)} and {last}" if init else last
        others = [n for n, d in owner.dependencies.items() if (d.dirs[-1] / name).is_file()]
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
            source = path.read_text(encoding="utf-8")
            target = _parse_module(source, str(path))

            target_main = _find_main(target)
            if target_main is not None:
                raise CompileError(Diagnostic(
                    str(path), target_main.line, target_main.col, len("main"),
                    f"imported module '{written}' must not define 'main'",
                ))

            key = imp.module = keys[path.resolve()] = key_for(written, pkg)
            program.modules[key] = target
            program.sources[key] = source
            program.paths[key] = str(path)
            visit(target, pkg, str(path), stack + [key])

    visit(root, package, root_filename, [root_name])
    return program
