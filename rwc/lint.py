"""`rwc lint` (spec 119): rules that are too much a matter of taste, or need
too much of the program, to be warnings of every build.

A rule is a generator that gets a Unit and yields Diagnostics; `@rule` adds it.
Rules work on the syntax tree as it was parsed, of code that compiles.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields, is_dataclass
from functools import partial
from pathlib import Path
from typing import Any, get_args

from . import ast_nodes as A
from .diagnostics import Diagnostic, Label, deep_recursion, too_deep
from .lexer import tokenize
from .loader import is_test_file, module_files
from .parser import parse

_STMTS = get_args(A.Stmt)


@dataclass
class Unit:
    """One module: a file, or the files of a directory module."""

    files: list[tuple[str, A.Module]]
    directory: bool = False

    @classmethod
    def load(cls, path: Path) -> Unit:
        paths = module_files(path) or [path]
        files = []
        for p in paths:
            with deep_recursion(partial(too_deep, str(p))):
                files.append((str(p), parse(tokenize(p.read_text(encoding="utf-8"), str(p)))))
        return cls(files, path.is_dir())

    def definitions(self) -> Iterator[tuple[str, str, Any]]:
        """The top-level definitions: file, what it is, and its node."""
        for file, m in self.files:
            for what, defs in (("function", m.functions), ("class", m.classes), ("enum", m.enums), ("trait", m.traits),
                               ("type alias", m.type_aliases), ("constant", m.constants)):
                for d in defs:
                    if "." not in d.name:   # the methods are in `functions` too
                        yield file, what, d

    def functions(self) -> Iterator[tuple[str, A.FuncDef]]:
        """Every function with a body, and the methods."""
        for file, m in self.files:
            for fn in [*m.functions, *(f for t in m.traits for f in t.methods)]:
                yield file, fn


Rule = Callable[[Unit], Iterator[Diagnostic]]
RULES: dict[str, Rule] = {}


def rule(name: str) -> Callable[[Rule], Rule]:
    """Add a rule. Its docstring says what it finds, for `rwc lint --rules`."""
    def add(f: Rule) -> Rule:
        RULES[name] = f
        return f
    return add


def lint(path: Path) -> list[Diagnostic]:
    """What the rules find in the module at `path`, in the order of the source."""
    unit = Unit.load(path)
    found = []
    with deep_recursion(lambda: too_deep(str(path))):
        for name, check in RULES.items():
            for d in check(unit):
                d.severity, d.code = "warning", name
                found.append(d)
    order = [file for file, _ in unit.files]
    return sorted(found, key=lambda d: (order.index(d.file), d.line, d.col))


# ---------- the syntax tree ----------
def _walk(node: object) -> Iterator[Any]:
    """`node` and every node in it."""
    if isinstance(node, (list, tuple)):
        for x in node:
            yield from _walk(x)
    elif is_dataclass(node):
        yield node
        for f in fields(node):
            yield from _walk(getattr(node, f.name))


def _used_names(node: object) -> Iterator[str]:
    """The names that `node` refers to. A local with the name of a definition
    counts as well, so a definition can seem used when it is not."""
    for n in _walk(node):
        if isinstance(n, A.Name):
            yield n.name
        elif isinstance(n, A.Call):
            yield n.module or n.callee
        elif isinstance(n, A.TypeName):
            yield n.module or n.name


def _import_names(imp: A.Import) -> list[str]:
    """The names that an import brings in."""
    if imp.names is None:
        return [imp.alias or imp.name]
    return [alias or name for name, alias in imp.names]


# ---------- rules ----------
@rule("unused-import")
def _unused_import(unit: Unit) -> Iterator[Diagnostic]:
    """an import that nothing in the module uses"""
    used = {name for _, m in unit.files for f in fields(A.Module) if f.name != "imports"
            for name in _used_names(getattr(m, f.name))}
    for file, m in unit.files:
        for imp in m.imports:
            for name in _import_names(imp):
                if name not in used:
                    yield Diagnostic(file, imp.line, imp.col, 6 if imp.names is None else 4,
                                     f"`{name}` is imported but not used", help="remove the import")


@rule("unused-function")
def _unused_function(unit: Unit) -> Iterator[Diagnostic]:
    """a function that neither the program nor another module can reach"""
    public = {name for _, m in unit.files for name in m.public}
    functions = {d.name: (file, d) for file, what, d in unit.definitions() if what == "function"}
    test = is_test_file(Path(unit.files[0][0]))
    if not (unit.directory or public or test or "main" in functions):
        return   # a library without `pub`: every name is visible
    todo = ["main", *public, *(n for n in functions if test and n.startswith("test_"))]
    for _, m in unit.files:
        # Everything that is not a top-level function counts as used.
        roots: list[object] = [fn for fn in m.functions if "." in fn.name]
        for root in (roots, m.classes, m.traits, m.constants, m.enums):
            todo.extend(_used_names(root))
    reached: set[str] = set()
    while todo:
        name = todo.pop()
        if name in functions and name not in reached:
            reached.add(name)
            todo.extend(_used_names(functions[name][1]))
    for name, (file, fn) in functions.items():
        if name not in reached and not name.startswith("_"):
            yield Diagnostic(file, fn.line, fn.col, 3, f"function `{name}` is never used",
                             help=f"remove it, or name it `_{name}` if it is unused on purpose")


@rule("unreachable-code")
def _unreachable_code(unit: Unit) -> Iterator[Diagnostic]:
    """a statement that can never run"""
    never = {"panic", "os_exit"} | {
        d.name for _, what, d in unit.definitions()
        if what == "function" and isinstance(d.return_type, A.TypeName) and d.return_type.name == "Never"}

    def ends(stmt: object) -> bool:
        """Whether nothing after `stmt` in the same block can run."""
        if isinstance(stmt, (A.Return, A.Break, A.Continue)):
            return True
        if isinstance(stmt, A.ExprStmt):
            call = stmt.expr
            return isinstance(call, A.Call) and call.module is None and call.callee in never
        if isinstance(stmt, A.If):
            return block_ends(stmt.then_body) and block_ends(stmt.else_body)
        if isinstance(stmt, A.With):
            return block_ends(stmt.body)
        if isinstance(stmt, A.While):
            return isinstance(stmt.cond, A.BoolLit) and stmt.cond.value and not breaks(stmt.body)
        if isinstance(stmt, A.MatchStmt):
            blocks = (stmt.some_block, stmt.none_block) if stmt.style == "option" else (stmt.ok_block, stmt.err_block)
            return all(block_ends(b or []) for b in blocks)
        if isinstance(stmt, A.ValueMatch):
            catch_all = any(not a.patterns and not a.tuple_pats for a in stmt.arms)
            return catch_all and all(block_ends(a.body) for a in stmt.arms)
        if isinstance(stmt, A.SelectStmt):
            return all(block_ends(a.body) for a in stmt.arms)
        return False

    def block_ends(block: list[A.Stmt]) -> bool:
        return any(ends(s) for s in block)

    def breaks(node: object) -> bool:
        """Whether a `break` in `node` leaves the loop around it."""
        if isinstance(node, (list, tuple)):
            return any(breaks(x) for x in node)
        if isinstance(node, (A.While, A.For, A.ForEach, A.LocalFunc)):
            return False
        return isinstance(node, A.Break) or is_dataclass(node) and any(breaks(getattr(node, f.name))
                                                                       for f in fields(node))

    for file, fn in unit.functions():
        for node in _walk(fn):
            for f in fields(node):
                block = getattr(node, f.name)
                if not (isinstance(block, list) and block and isinstance(block[0], _STMTS)):
                    continue
                for stmt, after in zip(block, block[1:], strict=False):
                    if ends(stmt):
                        yield Diagnostic(file, after.line, after.col, 1, "this code can never run", labels=[
                            Label(file, stmt.line, stmt.col, 1, "nothing after this statement runs")])
                        break


def _pattern_names(pattern: object) -> Iterator[str]:
    """The names that a pattern binds."""
    if isinstance(pattern, A.Name):
        yield pattern.name
    elif isinstance(pattern, (A.TuplePattern, A.CtorPattern)):
        for p in pattern.elems if isinstance(pattern, A.TuplePattern) else pattern.args:
            yield from _pattern_names(p)


def _declared(node: object) -> Iterator[tuple[str, int, int]]:
    """The locals that a node itself declares: name, line, and column. An
    assignment to a name that exists is here as well."""
    names: list[str | None] = []
    if isinstance(node, (A.Param, A.VarDecl, A.Assign)):
        names = [node.name]
    elif isinstance(node, (A.TupleAssign, A.ForEach)):
        names = [*node.names]
    elif isinstance(node, (A.For, A.With)):
        names = [node.var]
    elif isinstance(node, A.Lambda):
        names = [*node.params]
    elif isinstance(node, A.LocalFunc):
        names = [node.func.name]
    elif isinstance(node, A.SelectArm):
        names = [node.bind]
    elif isinstance(node, A.MatchStmt):
        names = [node.some_var, node.ok_var, node.err_var]
    elif isinstance(node, A.MatchArm):
        names = [node.bind, *(n for p in node.tuple_pats for n in _pattern_names(p))]
    for name in names:
        if name is not None and not name.startswith("_"):
            yield name, node.line, node.col   # type: ignore[attr-defined]


@rule("shadowed-name")
def _shadowed_name(unit: Unit) -> Iterator[Diagnostic]:
    """a local with the name of a definition, an import, or, in a closure, of a local outside"""
    outer = {d.name: (what, Label(file, d.line, d.col, 1, "defined here")) for file, what, d in unit.definitions()}
    for file, m in unit.files:
        for imp in m.imports:
            for name in _import_names(imp):
                outer.setdefault(name, ("import", Label(file, imp.line, imp.col, 1, "imported here")))

    def check(file: str, fn: object, enclosing: dict[str, Label]) -> Iterator[Diagnostic]:
        """`fn` is a function or a lambda; `enclosing` has the locals around it."""
        declared: dict[str, Label] = {}
        inner: list[object] = []

        def visit(node: object) -> Iterator[Diagnostic]:
            if isinstance(node, (list, tuple)):
                for x in node:
                    yield from visit(x)
                return
            if not is_dataclass(node):
                return
            if isinstance(node, (A.LocalFunc, A.Lambda)) and node is not fn:
                inner.append(node.func if isinstance(node, A.LocalFunc) else node)
                if isinstance(node, A.Lambda):
                    return
            for name, line, col in _declared(node):
                if name in declared:
                    continue
                declared[name] = Label(file, line, col, 1, "the local outside")
                if name in enclosing:
                    yield Diagnostic(file, line, col, 1, f"`{name}` shadows a local of the enclosing function",
                                     labels=[enclosing[name]])
                elif name in outer:
                    what, label = outer[name]
                    yield Diagnostic(file, line, col, 1, f"`{name}` shadows the {what} `{name}`", labels=[label])
            if not isinstance(node, A.LocalFunc):
                for f in fields(node):   # type: ignore[arg-type]
                    yield from visit(getattr(node, f.name))

        yield from visit(fn)
        for closure in inner:
            yield from check(file, closure, {**enclosing, **declared})

    for file, fn in unit.functions():
        yield from check(file, fn, {})


@rule("reassigned-variable")
def _reassigned_variable(unit: Unit) -> Iterator[Diagnostic]:
    """`x = ...` for a loop variable, or for a parameter that has not been read"""
    def loops(file: str, node: object, active: dict[str, Label]) -> Iterator[Diagnostic]:
        if isinstance(node, (list, tuple)):
            for x in node:
                yield from loops(file, x, active)
            return
        if not is_dataclass(node):
            return
        if isinstance(node, (A.Assign, A.TupleAssign)):
            for name in [node.name] if isinstance(node, A.Assign) else node.names:
                if name in active:
                    yield Diagnostic(file, node.line, node.col, len(name),
                                     f"loop variable `{name}` is assigned a new value", labels=[active[name]],
                                     help="use another variable, or a `while` loop")
        if isinstance(node, A.LocalFunc):
            active = {}
        inside = active
        if isinstance(node, (A.For, A.ForEach)):
            targets = [node.var] if isinstance(node, A.For) else node.names
            here = Label(file, node.line, node.col, 3, "the loop sets it")
            inside = {**active, **{n: here for n in targets if n != "_"}}
        for f in fields(node):   # type: ignore[arg-type]
            yield from loops(file, getattr(node, f.name), inside if f.name == "body" else active)

    for file, fn in unit.functions():
        yield from loops(file, fn.body, {})
        unread = {p.name: p for p in fn.params}
        for stmt in fn.body:
            # Only the statements before the first branch or loop: those always run.
            if not isinstance(stmt, (A.Assign, A.VarDecl, A.ExprStmt, A.TupleAssign)):
                break
            for name in _used_names(stmt):
                unread.pop(name, None)
            if isinstance(stmt, A.Assign) and stmt.name in unread:
                p = unread.pop(stmt.name)
                yield Diagnostic(file, stmt.line, stmt.col, len(stmt.name),
                                 f"parameter `{stmt.name}` is assigned a new value before it is read",
                                 labels=[Label(file, p.line, p.col, len(p.name), "its value is lost")],
                                 help="use another variable, or remove the parameter")
