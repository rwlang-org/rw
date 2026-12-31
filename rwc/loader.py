"""Module loader: resolves `import` statements into a program graph.

The entry `.rw` file may `import foo`, which is resolved to `foo.rw` in the
*same directory* as the entry file (spec 17), in the project's root or its
dependencies when there is an `rw.toml` (spec 105), or else in the bundled
standard library in `<repo>/stdlib/` (spec 54).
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
from .diagnostics import CompileError, Diagnostic
from .lexer import LexerError, tokenize
from .manifest import search_path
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

    `import foo` is resolved along the entry file's search path, then in the
    standard library (spec 105). Raises CompileError on a
    missing module, an import cycle, or a `main` defined in an imported module.
    """
    root_path = Path(root_filename)
    search = search_path(root_path.parent)
    root_name = root_path.stem

    root = _parse_module(root_source, root_filename)

    program = LoadedProgram(root=root, root_name=root_name)
    program.sources[root_name] = root_source
    program.paths[root_name] = root_filename

    # DFS over the import graph. `stack` holds the current import chain so we
    # can point at the cycle; `loaded` de-dups modules already parsed.
    loaded: Dict[str, A.Module] = {}

    def visit(mod: A.Module, mod_name: str, mod_filename: str, stack: List[str]) -> None:
        for imp in mod.imports:
            target = imp.module
            if target == root_name or target == mod_name:
                # Importing the entry file or oneself is a cycle.
                raise CompileError(Diagnostic(
                    mod_filename, imp.line, imp.col, max(1, len(target)),
                    f"import cycle detected: '{target}' is already being loaded",
                ))
            if target in stack:
                chain = " -> ".join(stack + [target])
                raise CompileError(Diagnostic(
                    mod_filename, imp.line, imp.col, max(1, len(target)),
                    f"import cycle detected: {chain}",
                ))
            # The program's own directory wins, so a local module can shadow
            # a stdlib one. A stdlib module only ever imports stdlib modules,
            # so a user's file never replaces one of its dependencies.
            std = stdlib_dir()
            if Path(mod_filename).resolve().parent == std.resolve():
                candidates = [std / f"{target}.rw"]
            else:
                candidates = [d / f"{target}.rw" for d in search.local]
                deps = [(name, d / f"{target}.rw") for name, d in search.dependencies]
                if not any(p.is_file() for p in candidates):
                    found = [name for name, p in deps if p.is_file()]
                    if len(found) > 1:
                        raise CompileError(Diagnostic(
                            mod_filename, imp.line, imp.col, max(1, len(target)),
                            f"module '{target}' is in more than one dependency: {', '.join(found)}",
                        ))
                candidates += [p for _, p in deps] + [std / f"{target}.rw"]
            target_path = next((p for p in candidates if p.is_file()), None)
            if target_path is None:
                *init, last = [str(c) for c in candidates]
                looked = f"{', '.join(init)} and {last}" if init else last
                raise CompileError(Diagnostic(
                    mod_filename, imp.line, imp.col, max(1, len(target)),
                    f"cannot find module '{target}' (looked for {looked})",
                ))
            if target in loaded:
                if Path(program.paths[target]).resolve() != target_path.resolve():
                    # Module names are global, so two files cannot both be `target`.
                    raise CompileError(Diagnostic(
                        mod_filename, imp.line, imp.col, max(1, len(target)),
                        f"module '{target}' is both {program.paths[target]} and {target_path}: "
                        f"a local module shadows a standard library module used by another import; "
                        f"rename the local one",
                    ))
                continue  # already parsed via another path
            target_source = target_path.read_text(encoding="utf-8")
            target_mod = _parse_module(target_source, str(target_path))

            target_main = _find_main(target_mod)
            if target_main is not None:
                raise CompileError(Diagnostic(
                    str(target_path), target_main.line, target_main.col, len("main"),
                    f"imported module '{target}' must not define 'main'",
                ))

            loaded[target] = target_mod
            program.modules[target] = target_mod
            program.sources[target] = target_source
            program.paths[target] = str(target_path)
            visit(target_mod, target, str(target_path), stack + [target])

    visit(root, root_name, root_filename, [root_name])
    return program
