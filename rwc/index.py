"""What each name in a program refers to, for the language server (spec 121).

The index walks the syntax tree of every module with the scopes of sema, and
records a symbol for each name by its position. It does so before sema, which
rewrites the tree; what depends on types, such as the `f` in `x.f`, is looked
up afterwards in sema's tables.

Positions are those of the module: in a directory module, the line says which
file as well (`LoadedProgram.locate`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Union, get_args

from . import ast_nodes as A
from . import types as T
from .lexer import Token, TokenKind, tokenize
from .loader import LoadedProgram, Sources, line_base, read_source
from .parser import placeholder_tokens
from .sema import BUILTIN_FUNCS, SIMPLE_BUILTIN_SIGS, Sema

# The name that completion puts at the cursor to ask what could be there.
PLACEHOLDER = "rw__cursor"

Position = tuple[str | None, int, int]   # module, line, column
_STMTS = get_args(A.Stmt)


@dataclass(eq=False)
class Symbol:
    """Something with a name. `line` is 0 if it is not in any file."""

    kind: str
    name: str
    module: str | None = None
    line: int = 0
    col: int = 0
    node: Any = None
    # The class, enum, trait, or function that this is a part of.
    owner: Symbol | None = None
    # Fields, methods, variants, or parameters.
    members: dict[str, Symbol] = field(default_factory=dict)
    # What `import m as x` or `from m import f as x` gives the name x to.
    target: Symbol | None = None
    # The method of a trait that this method of an impl is for.
    implements: Symbol | None = None
    # For a local: the expressions that read it, and how to get its type.
    reads: list[A.Name] = field(default_factory=list)
    declared_type: Callable[[], T.Type | None] | None = None

    def final(self) -> Symbol:
        return self.target.final() if self.target else self

    def group(self) -> Symbol:
        """The symbol that stands for all those that share this name."""
        return self.implements or self


Env = dict[str, Symbol]
# What is before the dot: a module, a class, or an enum; or a value's type.
Container = Symbol | T.Type | None


class _Text:
    """The tokens of a module, by position, and the lines of its files."""

    def __init__(self, files: list[str], sources: Sources | None) -> None:
        self.tokens: list[Token] = []
        self.sources: list[str] = []
        for i, name in enumerate(files):
            source = read_source(Path(name), sources)
            self.sources.append(source)
            self.tokens.extend(self._flat(tokenize(source, name, line_base(i) + 1)))
        self.at = {(t.line, t.col): i for i, t in enumerate(self.tokens) if t.value}

    def _flat(self, tokens: list[Token]) -> Iterator[Token]:
        for t in tokens:
            yield t
            for kind, text, line, col in t.parts or []:
                if kind == "expr":
                    inner = placeholder_tokens(text.strip(), line, col + len(text) - len(text.lstrip()))
                    yield from self._flat([x for x in inner if x.kind not in (
                        TokenKind.NEWLINE, TokenKind.EOF, TokenKind.INDENT, TokenKind.DEDENT)])

    def after(self, line: int, col: int) -> Iterator[Token]:
        """The tokens from the one at line:col."""
        i = self.at.get((line, col))
        if i is not None:
            yield from self.tokens[i:]

    def name_after(self, line: int, col: int, name: str) -> tuple[int, int]:
        """Where `name` is first written after line:col, or (0, 0)."""
        for t in self.after(line, col):
            if t.kind == TokenKind.IDENT and t.value == name:
                return t.line, t.col
        return 0, 0


class Index:
    """`uses` has the symbol of every name, by the position of the name."""

    def __init__(self, program: LoadedProgram, sema: Sema, sources: Sources | None = None,
                 skip_root: bool = False) -> None:
        self.program = program
        self.sema = sema
        self.uses: dict[Position, Symbol] = {}
        # For the placeholder: the locals, or what is before the dot.
        self.cursor_env: tuple[str | None, Env] | None = None
        self.cursor_container: Container = None
        self.defs: dict[str | None, dict[str, Symbol]] = {}
        self.modules: dict[str | None, Symbol] = {}
        self.text: dict[str | None, _Text] = {}
        # Every name a module can use without a dot, and the modules it can use with one.
        self.names: dict[str | None, dict[str, Symbol]] = {}
        self.qualifiers: dict[str | None, dict[str, Symbol]] = {}
        self.builtins = {n: Symbol("builtin", n) for n in BUILTIN_FUNCS}
        self._nodes: dict[Position, Symbol] = {}   # by the position of the definition's node
        self._later: list[Callable[[], None]] = []

        mods: dict[str | None, A.Module] = {name: mod for name, mod in program.modules.items()}   # noqa: C416
        if not skip_root:
            mods = {None: program.root, **mods}
        for key, mod in mods.items():
            self.text[key] = _Text(self.files(key), sources)
            self.modules[key] = Symbol("module", Path(self.path(key)).stem, key, 1, 1)
            self._define(key, mod)
        for key, mod in mods.items():
            _Imports(self, key, mod)
        for key, mod in mods.items():
            _Walker(self, key).module(mod)

    def resolve(self) -> None:
        """Look up what depends on types. Call it after sema."""
        for f in self._later:
            f()
        self._later = []

    # ---------- places ----------
    def path(self, module: str | None) -> str:
        return self.program.paths[self.program.root_name if module is None else module]

    def files(self, module: str | None) -> list[str]:
        path = self.path(module)
        return self.program.files.get(path, [path])

    def place(self, module: str | None, line: int) -> tuple[str, int]:
        """The file and the line in it."""
        return self.program.locate(self.path(module), line)

    def positions(self, file: Path) -> Iterator[tuple[str | None, int]]:
        """The modules that `file` is a part of, with what to add to its lines."""
        for module in self.text:
            for i, name in enumerate(self.files(module)):
                if Path(name).resolve() == file:
                    yield module, line_base(i)

    def symbol_at(self, file: Path, line: int, col: int) -> tuple[Symbol, int] | None:
        """The symbol of the name at, or ending at, line:col, and its column."""
        for module, base in self.positions(file):
            for c in range(col, 0, -1):
                sym = self.uses.get((module, base + line, c))
                if sym is not None:
                    return (sym, c) if col <= c + len(self.written(module, base + line, c)) else None
        return None

    def written(self, module: str | None, line: int, col: int) -> str:
        text = self.text[module]
        return text.tokens[text.at[(line, col)]].value

    def source_line(self, module: str | None, line: int) -> str:
        file, n = self.place(module, line)
        return self.text[module].sources[self.files(module).index(file)].split("\n")[n - 1]

    # ---------- definitions ----------
    def _add(self, key: str | None, kind: str, name: str, node: Any, at: tuple[int, int],
             owner: Symbol | None = None) -> Symbol:
        sym = Symbol(kind, name, key, *at, node=node, owner=owner)
        self.use(key, *at, sym)
        if owner is None:
            self.defs[key].setdefault(name, sym)
        else:
            owner.members.setdefault(name, sym)
        return sym

    def _define(self, key: str | None, mod: A.Module) -> None:
        self.defs[key] = {}
        name_at = self.text[key].name_after

        def method(owner: Symbol, fn: A.FuncDef) -> None:
            name = fn.name.split(".", 1)[1]
            self._nodes[(key, fn.line, fn.col)] = self._add(
                key, "method", name, fn, name_at(fn.line, fn.col, name), owner)

        for fn in mod.functions:
            if "." not in fn.name:
                self._nodes[(key, fn.line, fn.col)] = self._add(
                    key, "function", fn.name, fn, name_at(fn.line, fn.col, fn.name))
        for c in mod.classes:
            cls = self._add(key, "class", c.name, c, name_at(c.line, c.col, c.name))
            for f in c.fields:
                self._add(key, "field", f.name, f, (f.line, f.col), cls)
            for fn in c.method_defs:
                method(cls, fn)
        for e in mod.enums:
            enum = self._add(key, "enum", e.name, e, name_at(e.line, e.col, e.name))
            for variant, pos in zip(e.variants, e.variant_pos, strict=True):
                self._add(key, "variant", variant, e, pos, enum)
        for t in mod.traits:
            # `trait` itself is a name token.
            trait = self._add(key, "trait", t.name, t, self._second(key, t.line, t.col))
            for fn in t.methods:
                method(trait, fn)
        for alias in mod.type_aliases:
            self._add(key, "type alias", alias.name, alias, name_at(alias.line, alias.col, alias.name))
        for const in mod.constants:
            self._add(key, "constant", const.name, const, (const.line, const.col))
        for impl in mod.impls:
            holder = Symbol("impl", impl.trait.name, key, impl.line, impl.col, impl)
            for fn in impl.methods:
                method(holder, fn)

    def _second(self, key: str | None, line: int, col: int) -> tuple[int, int]:
        tokens = self.text[key].after(line, col)
        next(tokens, None)
        t = next(tokens, None)
        return (t.line, t.col) if t else (0, 0)

    def use(self, key: str | None, line: int, col: int, sym: Symbol | None, written: str | None = None) -> None:
        """Record that the name at line:col is `sym`, if that is what is
        written there: the parser makes up some nodes."""
        i = self.text[key].at.get((line, col))
        if sym is not None and i is not None and self.text[key].tokens[i].value == (written or sym.name):
            self.uses.setdefault((key, line, col), sym)

    # ---------- types ----------
    def _of_function(self, key: Any) -> Symbol | None:
        sig = self.sema.result.functions.get(key)
        return self._nodes.get((key[0], sig.node.line, sig.node.col)) if sig else None

    def members(self, container: Container) -> dict[str, Symbol]:
        """What can follow the dot."""
        if container is None:
            return {}
        if isinstance(container, Symbol):
            if container.kind == "module":
                return self.visible(container.module)
            # A type: its static methods, or its variants.
            statics = container.node.statics if container.kind == "class" else container.members
            return {n: s for n, s in container.members.items() if n in statics}
        found = {}
        if isinstance(container, T.ClassType):
            cls = self.defs.get(container.module, {}).get(container.short_name)
            if cls is not None and cls.kind == "class":
                found = {n: s for n, s in cls.members.items() if n not in cls.node.statics}
        for name, key in self.sema.methods_of(container).items():
            sym = self._of_function(key)
            if sym is not None:
                found.setdefault(name, sym)
        return found

    def visible(self, module: str | None) -> dict[str, Symbol]:
        """The definitions of a module that others can use."""
        mod = self.program.modules.get(module) if module else None
        return {n: s for n, s in self.defs.get(module, {}).items() if mod is None or not mod.sealed or n in mod.public}

    def type_of(self, sym: Symbol) -> T.Type | None:
        """The type of a local."""
        found = sym.declared_type() if sym.declared_type else None
        if found is None:
            found = next((t for n in sym.reads if (t := self.sema.result.expr_types.get(id(n)))), None)
        return None if found is None or T.ERROR_NAME in str(found) else found

    # ---------- what to show ----------
    def header(self, sym: Symbol) -> str:
        """The source of a definition, up to its body."""
        text = self.text[sym.module]
        node = sym.node
        by_name = sym.kind in ("parameter", "field", "variant", "constant")
        line, col = (sym.line, sym.col) if by_name else (node.line, node.col)
        depth = 0
        taken: list[Token] = []
        block = sym.kind in ("function", "method", "class", "enum", "trait", "impl")
        for t in text.after(line, col):
            if t.kind in (TokenKind.NEWLINE, TokenKind.EOF) or depth == 0 and (
                    block and t.kind == TokenKind.COLON
                    or sym.kind == "parameter" and t.kind in (TokenKind.COMMA, TokenKind.RPAREN)):
                break
            depth += {TokenKind.LPAREN: 1, TokenKind.LBRACK: 1, TokenKind.LBRACE: 1,
                      TokenKind.RPAREN: -1, TokenKind.RBRACK: -1, TokenKind.RBRACE: -1}.get(t.kind, 0)
            taken.append(t)
        if not taken:
            return sym.name
        source = text.sources[self.files(sym.module).index(self.place(sym.module, line)[0])]
        return " ".join(source[taken[0].start:taken[-1].end].split())

    def describe(self, sym: Symbol) -> tuple[str, str]:
        """The declaration of a symbol, and what else there is to say."""
        sym = sym.final()
        if sym.kind == "builtin":
            sig = SIMPLE_BUILTIN_SIGS.get(sym.name)
            if sig is None:
                return sym.name, "builtin function"
            return f"def {sym.name}({', '.join(map(str, sig[0]))}) -> {sig[1]}", "builtin function"
        if sym.kind == "module":
            return f"import {sym.name}", self.comment(sym)
        if sym.kind == "type parameter":
            bounds = " + ".join(b.name for b in sym.node.bounds)
            return f"{sym.name}: {bounds}" if bounds else sym.name, "type parameter"
        if sym.kind == "variable" or sym.kind == "parameter" and not isinstance(sym.node, A.Param):
            ty = self.type_of(sym)
            return f"{sym.name}: {ty}" if ty is not None else sym.name, sym.kind
        if sym.kind == "parameter":
            ty = self.type_of(sym)
            return f"self: {ty}" if sym.name == "self" and ty is not None else self.header(sym), sym.kind
        notes = []
        if sym.owner is not None:
            notes.append(f"{sym.kind} of `{sym.owner.name}`")
        if comment := self.comment(sym):
            notes.append(comment)
        return self.header(sym), "\n\n".join(notes)

    def comment(self, sym: Symbol) -> str:
        """The comment above a definition, or at the start of a module."""
        line = 1 if sym.kind == "module" else getattr(sym.node, "line", sym.line)
        if sym.kind in ("field", "variant"):
            line = sym.line
        file, n = self.place(sym.module, line)
        lines = self.text[sym.module].sources[self.files(sym.module).index(file)].splitlines()
        if sym.kind == "module":
            first = 0
            while n <= len(lines) and lines[n - 1].startswith("#"):
                n += 1
        else:
            first = n - 1
            while first > 0 and lines[first - 1].lstrip().startswith("#"):
                first -= 1
        return "\n".join(ln.strip().lstrip("#").removeprefix(" ") for ln in lines[first:n - 1])


class _Imports:
    """Binds the names that the imports of a module bring in."""

    def __init__(self, index: Index, key: str | None, mod: A.Module) -> None:
        text = index.text[key]
        names = index.names[key] = dict(index.defs[key])
        qualifiers = index.qualifiers[key] = {}
        for imp in mod.imports:
            # The names of `import a.b as c` / `from a.b import f as g, h`.
            words = []
            for t in text.after(imp.line, imp.col):
                if t.kind == TokenKind.NEWLINE:
                    break
                if t.kind == TokenKind.IDENT:
                    words.append(t)
            target = index.modules.get(imp.module)
            if target is None or not words:
                continue
            words = words[1:] if imp.package else words
            index.use(key, words[0].line, words[0].col, target)

            def bind(sym: Symbol, alias: Token | None) -> Symbol:
                if alias is None:
                    return sym
                renamed = Symbol("alias", alias.value, key, alias.line, alias.col, target=sym)
                index.use(key, alias.line, alias.col, renamed)
                return renamed

            if imp.names is None:
                bound = bind(target, words[1] if imp.alias else None)
                qualifiers.setdefault(imp.alias or imp.name, bound)
                continue
            rest = iter(words[1:])
            # Two files of a directory module can import the same name.
            wanted = {alias or name for name, alias in imp.names}
            listed = [(name, alias) for name, alias in imp.names] if len(words) - 1 == sum(
                1 + (a is not None) for _, a in imp.names) else []
            for name, alias in listed:
                t, renamed = next(rest), next(rest) if alias else None
                sym = index.defs[imp.module].get(name)
                if sym is None:
                    continue
                index.use(key, t.line, t.col, sym)
                bound = bind(sym, renamed)
                if (alias or name) in wanted:
                    names.setdefault(alias or name, bound)


class _Walker:
    """Walks the definitions of one module with their scopes."""

    def __init__(self, index: Index, key: str | None) -> None:
        self.index = index
        self.key = key
        self.text = index.text[key]
        self.names = index.names[key]
        self.qualifiers = index.qualifiers[key]
        self.type_params: dict[str, Symbol] = {}
        self.result = index.sema.result

    def use(self, line: int, col: int, sym: Symbol | None, written: str | None = None) -> None:
        self.index.use(self.key, line, col, sym, written)

    # ---------- top level ----------
    def module(self, mod: A.Module) -> None:
        for fn in mod.functions:
            if "." not in fn.name:
                self.function(fn, {})
        for c in mod.classes:
            self.type_params = self._type_params(c.type_params)
            for f in c.fields:
                self.type(f.type_expr)
                self.expr(f.default, {})
            for fn in c.method_defs:
                self.function(fn, {})
            self.type_params = {}
        for e in mod.enums:
            self.type_params = self._type_params(e.type_params)
            self.type(e.payloads)
            self.type_params = {}
        for t in mod.traits:
            for fn in t.methods:
                self.function(fn, {})
        for alias in mod.type_aliases:
            self.type(alias.target)
        for const in mod.constants:
            self.type(const.type_expr)
            self.expr(const.value, {})
        for impl in mod.impls:
            self.type([impl.trait, impl.type_expr])
            trait = self._type_symbol(impl.trait)
            for fn in impl.methods:
                sym = self.index._nodes.get((self.key, fn.line, fn.col))
                if sym is not None and trait is not None:
                    sym.implements = trait.members.get(sym.name)
                self.function(fn, {})

    def _type_params(self, params: list[A.TypeParam]) -> dict[str, Symbol]:
        found = {}
        for p in params:
            sym = self.index.uses.get((self.key, p.line, p.col))   # a method has those of its class
            if sym is None:
                sym = Symbol("type parameter", p.name, self.key, p.line, p.col, p)
                self.use(p.line, p.col, sym)
            found[p.name] = sym
            self.type(p.bounds)
        return found

    def function(self, fn: A.FuncDef, env: Env) -> None:
        outer = self.type_params
        self.type_params = {**outer, **self._type_params(fn.type_params)}
        sym = self.index._nodes.get((self.key, fn.line, fn.col))
        env = dict(env)
        for p in fn.params:
            self.type(p.type_expr)
            self.expr(p.default, {})
            param = Symbol("parameter", p.name, self.key, p.line, p.col, p, sym)
            # An impl renames its methods, so look at the name only then.
            param.declared_type = lambda p=p: self.result.local_types.get((self.key, fn.name, p.name))   # type: ignore[misc]
            self.use(p.line, p.col, param)
            env[p.name] = param
            if sym is not None:
                sym.members[p.name] = param
        self.type(fn.return_type)
        self.block(fn.body, env)
        self.type_params = outer

    # ---------- types ----------
    def _type_symbol(self, ty: A.TypeName) -> Symbol | None:
        if ty.module is not None:
            module = self.qualifiers.get(ty.module)
            return self.index.defs.get(module.final().module, {}).get(ty.name) if module else None
        found = self.type_params.get(ty.name) or self.names.get(ty.name)
        return found.final() if found else None

    def type(self, node: object) -> None:
        """Record the names in a type expression, or a list of them."""
        if isinstance(node, (list, tuple)):
            for x in node:
                self.type(x)
        elif isinstance(node, A.TypeName):
            if node.module is not None:
                module = self.qualifiers.get(node.module)
                self.use(node.line, node.col, module)
                at = self._member_at(node.line, node.col)
                if node.name == PLACEHOLDER and module is not None:
                    self.index.cursor_container = module.final()
                self.use(*at, self._type_symbol(node))
            else:
                if node.name == PLACEHOLDER:
                    self.index.cursor_env = (self.key, dict(self.type_params))
                self.use(node.line, node.col, self.type_params.get(node.name) or self.names.get(node.name))
            self.type(node.args)
        elif is_dataclass(node):
            for f in fields(node):
                self.type(getattr(node, f.name))

    def _member_at(self, line: int, col: int) -> tuple[int, int]:
        """Where the `b` of the `a.b` at line:col is."""
        i = self.text.at.get((line, col))
        if i is None or i + 2 >= len(self.text.tokens):
            return 0, 0
        t = self.text.tokens[i + 2]
        return t.line, t.col

    # ---------- statements ----------
    def _local(self, name: str, at: tuple[int, int], env: Env,
               type_: Callable[[], T.Type | None] | None = None, kind: str = "variable") -> None:
        if name != "_":
            env[name] = Symbol(kind, name, self.key, *at, declared_type=type_)
            self.use(*at, env[name])

    def _assigned(self, name: str, at: tuple[int, int], env: Env, type_: Callable[[], T.Type | None]) -> None:
        """`name = ...`, which declares it if it is not there yet."""
        if name in env:
            self.use(*at, env[name])
        else:
            self._local(name, at, env, type_)

    def block(self, stmts: list[A.Stmt] | None, env: Env) -> None:
        for s in stmts or []:
            self.stmt(s, env)

    def stmt(self, s: Any, env: Env) -> None:
        find = self.text.name_after
        types = self.result
        if isinstance(s, A.VarDecl):
            self.type(s.type_expr)
            self.expr(s.value, env)
            at = find(s.line, s.col, s.name) if s.implicit else (s.line, s.col)
            if s.implicit:
                self._assigned(s.name, at, env, lambda: T.INT)
            else:
                self._local(s.name, at, env, lambda: types.decl_types.get(id(s)))
        elif isinstance(s, A.Assign):
            self.expr(s.value, env)
            self._assigned(s.name, (s.line, s.col), env, lambda: types.decl_types.get(id(s)))
        elif isinstance(s, A.TupleAssign):
            self.expr(s.value, env)
            for i, name in enumerate(s.names):
                self._assigned(name, find(s.line, s.col, name), env,
                               lambda i=i: types.unpack_decls.get((id(s), i)))   # type: ignore[misc]
        elif isinstance(s, A.FieldAssign):
            self.expr(A.FieldAccess(s.obj, s.field, s.line, s.col), env)
            self.expr(s.value, env)
        elif isinstance(s, A.LocalFunc):
            sym = Symbol("function", s.func.name, self.key, *find(s.line, s.col, s.func.name), node=s.func)
            self.use(sym.line, sym.col, sym)
            self.index._nodes[(self.key, s.func.line, s.func.col)] = sym
            env[sym.name] = sym
            self.function(s.func, env)
        elif isinstance(s, A.If):
            self.expr(s.cond, env)
            self.block(s.then_body, dict(env))
            self.block(s.else_body, dict(env))
        elif isinstance(s, A.While):
            self.expr(s.cond, env)
            self.block(s.body, dict(env))
        elif isinstance(s, A.ForEach):
            self.block(s.body, self.loop(s, env))
        elif isinstance(s, A.With):
            self.expr(s.expr, env)
            inner = dict(env)
            if s.var is not None:
                self._local(s.var, self._bound_by_as(s.line, s.col, s.var), inner, lambda: types.with_types.get(id(s)))
            self.block(s.body, inner)
        elif isinstance(s, A.MatchStmt):
            self.expr(s.target, env)
            self.match_payload(s, env)
        elif isinstance(s, A.ValueMatch):
            self.expr(s.target, env)
            for arm in s.arms:
                inner = dict(env)
                bound: set[str] = set()
                for p in [*arm.patterns, *arm.tuple_pats]:
                    self.pattern(p, inner, bound)
                if arm.bind is not None:
                    self._local(arm.bind, find(arm.line, arm.col, arm.bind), inner,
                                lambda: types.expr_types.get(id(s.target)))
                self.block(arm.body, inner)
        elif isinstance(s, A.SelectStmt):
            for sel in s.arms:
                for e in (sel.chan, sel.value, sel.timeout):
                    self.expr(e, env)
                inner = dict(env)
                if sel.bind is not None:
                    self._local(sel.bind, self._bound_by_as(sel.line, sel.col, sel.bind), inner)
                self.block(sel.body, inner)
        elif isinstance(s, A.Defer):
            self.stmt(s.stmt, env)
        else:   # only expressions
            for f in fields(s):
                self.expr(getattr(s, f.name), env)

    def loop(self, s: A.ForEach, env: Env) -> Env:
        """The scope of the body of a loop."""
        self.expr(s.iterable, env)
        inner = dict(env)

        def type_of(i: int) -> T.Type | None:
            elem = self.result.foreach_types.get(id(s))
            return elem.elems[i] if len(s.names) > 1 and isinstance(elem, T.TupleType) else elem

        for i, name in enumerate(s.names):
            self._assigned(name, self.text.name_after(s.line, s.col, name), inner,
                           lambda i=i: type_of(i))   # type: ignore[misc]
        return inner

    def _bound_by_as(self, line: int, col: int, name: str) -> tuple[int, int]:
        before = None
        for t in self.text.after(line, col):
            if before == TokenKind.KW_AS and t.value == name:
                return t.line, t.col
            before = t.kind
        return 0, 0

    def match_payload(self, s: A.MatchStmt, env: Env) -> None:
        """The arms of a match on an Option or a Result."""
        # The tree does not say where the arms are, but all of them are in the
        # column of the first one.
        cases: dict[str, tuple[int, int]] = {}
        column = None
        toks = self.text.tokens
        for i in range(self.text.at.get((s.line, s.col), len(toks)), len(toks) - 3):
            if toks[i].kind == TokenKind.KW_CASE and column in (None, toks[i].col):
                column = toks[i].col
                cases.setdefault(toks[i + 1].value, (toks[i + 3].line, toks[i + 3].col))
                if len(cases) == 2:
                    break

        def payload(of: Callable[[Any], T.Type]) -> Callable[[], T.Type | None]:
            def get() -> T.Type | None:
                ty = self.result.expr_types.get(id(s.target))
                return of(ty) if isinstance(ty, (T.OptionType, T.ResultType)) else None
            return get

        for ctor, var, body, ty in (
                ("Some", s.some_var, s.some_block, payload(lambda t: t.inner)), ("None", None, s.none_block, None),
                ("Ok", s.ok_var, s.ok_block, payload(lambda t: t.ok)),
                ("Err", s.err_var, s.err_block, payload(lambda t: t.err))):
            inner = dict(env)
            if var is not None:
                self._local(var, cases.get(ctor, (0, 0)), inner, ty)
            self.block(body, inner)

    def pattern(self, p: Any, env: Env, bound: set[str]) -> None:
        if isinstance(p, A.Name):
            if p.name in bound:   # in another alternative of the same arm
                self.use(p.line, p.col, env[p.name])
            elif p.name != "_":
                bound.add(p.name)
                self._local(p.name, (p.line, p.col), env)
        elif isinstance(p, A.TuplePattern):
            for x in p.elems:
                self.pattern(x, env, bound)
        elif isinstance(p, A.CtorPattern):
            if isinstance(p.ctor, A.FieldAccess):
                self.expr(p.ctor, {})
            for x in p.args:
                self.pattern(x, env, bound)
        else:
            self.expr(p, {})

    # ---------- expressions ----------
    def _named(self, e: A.Expr, env: Env) -> Symbol | None:
        """The module, class, or enum that `e` names, if it is one."""
        found = None
        if isinstance(e, A.Name) and e.name not in env:
            found = self.names.get(e.name)
            if found is None or found.final().kind not in ("class", "enum"):
                found = self.qualifiers.get(e.name)
        elif isinstance(e, A.FieldAccess):
            module = self._named(e.obj, env)
            if module is not None and module.kind == "module":
                found = self.index.defs.get(module.module, {}).get(e.field)
        found = found.final() if found else None
        return found if found and found.kind in ("module", "class", "enum") else None

    def expr(self, e: Any, env: Env) -> None:
        if isinstance(e, (list, tuple)):
            for x in e:
                self.expr(x, env)
        elif isinstance(e, _STMTS):   # the match of a MatchExpr
            self.stmt(e, env)
        elif isinstance(e, A.Name):
            self.name(e.name, e, env)
            if e.name in env:
                env[e.name].reads.append(e)
        elif isinstance(e, A.Call):
            self.call(e, env)
        elif isinstance(e, A.CallValue):
            if isinstance(e.callee, A.FieldAccess):
                self.member(e.callee, env, id(e))
            else:
                self.expr(e.callee, env)
            at = (e.callee.line, e.callee.col) if isinstance(e.callee, A.FieldAccess) else (0, 0)
            self.args(e.args, at, env)
        elif isinstance(e, A.FieldAccess):
            self.member(e, env, id(e))
        elif isinstance(e, A.Lambda):
            inner = dict(env)
            for name in e.params:
                self._local(name, self.text.name_after(e.line, e.col, name), inner, kind="parameter")
            self.expr(e.body, inner)
        elif isinstance(e, A.ListComp):
            inner = self.loop(e.loop, env)
            self.expr([e.elem, e.cond], inner)
        elif is_dataclass(e):
            for f in fields(e):
                self.expr(getattr(e, f.name), env)

    def name(self, name: str, at: A.Name | A.Call, env: Env) -> None:
        if name == PLACEHOLDER:
            self.index.cursor_env = (self.key, {**self.type_params, **env})
        found = env.get(name) or self.names.get(name) or self.qualifiers.get(name) or self.index.builtins.get(name)
        self.use(at.line, at.col, found)

    def call(self, e: A.Call, env: Env) -> None:
        if e.module is None:
            self.name(e.callee, e, env)
            self.args(e.args, (e.line, e.col), env)
            return
        at = self._member_at(e.line, e.col)
        local = env.get(e.module)
        self.name(e.module, A.Name(e.module, e.line, e.col), env)
        named = None if local else self._named(A.Name(e.module, e.line, e.col), env)

        def resolve() -> None:
            if local is not None:
                self._use_member(at, e.callee, self.index.type_of(local), id(e))
            else:
                self._use_member(at, e.callee, named, id(e))
        self.index._later.append(resolve)
        self.args(e.args, at, env)

    def member(self, e: A.FieldAccess, env: Env, call: int) -> None:
        self.expr(e.obj, env)
        named = self._named(e.obj, env)

        def resolve() -> None:
            container = named if named is not None else self.result.expr_types.get(id(e.obj))
            self._use_member((e.line, e.col), e.field, container, call)
        self.index._later.append(resolve)

    def _use_member(self, at: tuple[int, int], name: str, container: Container, call: int) -> None:
        if name == PLACEHOLDER:
            self.index.cursor_container = container
        key = self.result.method_calls.get(call) or self.result.method_refs.get(call)
        sym = self.index._of_function(key) if key else None
        if sym is None:
            sym = self.index.members(container).get(name)
        self.use(*at, sym, name)

    def args(self, args: list[A.Expr], callee_at: tuple[int, int], env: Env) -> None:
        """The arguments of the call of the name at `callee_at`."""
        def resolve(a: A.KeywordArg) -> Callable[[], None]:
            def find() -> None:
                callee = self.index.uses.get((self.key, *callee_at))
                if callee is not None:
                    sym = callee.final().members.get(a.name)
                    if sym is not None and sym.kind in ("parameter", "field"):
                        self.use(a.line, a.col, sym)
            return find

        for a in args:
            if isinstance(a, A.KeywordArg):
                self.expr(a.value, env)
                self.index._later.append(resolve(a))
            else:
                self.expr(a, env)
