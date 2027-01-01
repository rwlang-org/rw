"""Recursive-descent parser for rw.

The grammar is in docs/specs/02-syntax-and-types.md; tests/test_grammar.py checks
that the two agree.
"""

from __future__ import annotations

import re
from typing import List, Optional, Union

from . import ast_nodes as A
from .diagnostics import TOO_DEEP, deep_recursion
from .lexer import LexerError, Token, TokenKind, tokenize


_FORMAT_SPEC = re.compile(r"(?:(.)?([<>^]))?(\+)?(0)?([1-9][0-9]*)?(?:\.([0-9]+))?([dxXobfe])?", re.DOTALL)
_MAX_WIDTH, _MAX_PRECISION = 1000, 100


def _parse_format_spec(text: str, line: int, col: int) -> A.FormatSpec:
    """The part of `{x:...}` after the colon (spec 92)."""
    m = _FORMAT_SPEC.fullmatch(text)
    if m is None or not text:
        raise ParserError(
            f"invalid format spec `{text}`; it has the form `[[fill]align][+][0][width][.precision][type]`",
            line, col, max(1, len(text)))
    fill, align, plus, zero, width, precision, type_ = m.groups()
    spec = A.FormatSpec(fill or " ", align or "", plus is not None, zero is not None, int(width or 0),
                        None if precision is None else int(precision), type_ or "")
    if spec.zero and spec.align:
        problem = "`0` cannot be combined with an alignment; use `0` as the fill character"
    elif spec.width > _MAX_WIDTH:
        problem = f"the width of a format spec is at most {_MAX_WIDTH}"
    elif (spec.precision or 0) > _MAX_PRECISION:
        problem = f"the precision of a format spec is at most {_MAX_PRECISION}"
    else:
        return spec
    raise ParserError(problem, line, col, len(text))


class ParserError(Exception):
    def __init__(self, message: str, line: int, col: int, length: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.length = length


_CMP_TOKENS: dict[TokenKind, str] = {
    TokenKind.EQ: "==",
    TokenKind.NE: "!=",
    TokenKind.LT: "<",
    TokenKind.LE: "<=",
    TokenKind.GT: ">",
    TokenKind.GE: ">=",
}

_ADD_TOKENS: dict[TokenKind, str] = {
    TokenKind.PLUS: "+",
    TokenKind.MINUS: "-",
}

_MUL_TOKENS: dict[TokenKind, str] = {
    TokenKind.STAR: "*",
    TokenKind.SLASH: "/",
    TokenKind.PERCENT: "%",
}

_SHIFT_TOKENS: dict[TokenKind, str] = {
    TokenKind.LSHIFT: "<<",
    TokenKind.RSHIFT: ">>",
}

_BITAND_TOKENS: dict[TokenKind, str] = {
    TokenKind.AMP: "&",
}

_BITXOR_TOKENS: dict[TokenKind, str] = {
    TokenKind.CARET: "^",
}

_BITOR_TOKENS: dict[TokenKind, str] = {
    TokenKind.PIPE: "|",
}


_DEFINITION_KEYWORDS = frozenset({
    TokenKind.KW_IMPORT, TokenKind.KW_FROM, TokenKind.KW_DEF, TokenKind.KW_EXTERN, TokenKind.KW_TYPE,
    TokenKind.KW_CLASS, TokenKind.KW_ENUM})


def placeholder_tokens(text: str, line: int, col: int) -> List[Token]:
    """The tokens of `{text}` in an f-string, where `text` is at line:col."""
    try:
        toks = tokenize(text)
    except LexerError as e:
        raise ParserError(e.message, line, col + e.col - 1, e.length) from e
    for tok in toks:
        if tok.parts:
            tok.parts = [(kind, t, ln + line - 1, c + col - 1 if ln == 1 else c) for kind, t, ln, c in tok.parts]
        if tok.line == 1:
            tok.col += col - 1
        tok.line += line - 1
    return toks


class Parser:
    def __init__(self, tokens: List[Token]) -> None:
        self.toks = tokens
        self.i = 0

    # ------- token helpers -------
    @property
    def cur(self) -> Token:
        return self.toks[self.i]

    def peek(self, off: int = 1) -> Token:
        j = self.i + off
        if j >= len(self.toks):
            return self.toks[-1]
        return self.toks[j]

    def eat(self, kind: TokenKind, what: Optional[str] = None) -> Token:
        if self.cur.kind != kind:
            label = what or kind.name
            raise ParserError(
                f"expected {label}, got {self.cur.kind.name} ({self.cur.value!r})",
                self.cur.line,
                self.cur.col,
                max(1, len(self.cur.value)),
            )
        t = self.cur
        self.i += 1
        return t

    def _next_item(self, closer: TokenKind) -> bool:
        """After an item of a bracketed list: consume a `,` and tell whether
        another item follows. A trailing comma before `closer` is allowed
        (spec 85)."""
        return self.match(TokenKind.COMMA) is not None and self.cur.kind != closer

    def match(self, *kinds: TokenKind) -> Optional[Token]:
        if self.cur.kind in kinds:
            t = self.cur
            self.i += 1
            return t
        return None

    def skip_newlines(self) -> None:
        while self.cur.kind == TokenKind.NEWLINE:
            self.i += 1

    # ------- entry -------
    def parse_module(self) -> A.Module:
        mod = A.Module()
        self.skip_newlines()
        while self.cur.kind != TokenKind.EOF:
            self._parse_definition(mod)
            self.skip_newlines()
        return mod

    def parse_cell(self) -> "tuple[A.Module, List[A.Stmt]]":
        """Input of `rwc repl` (spec 124): definitions and statements. A name in
        capitals with a type is a constant, another one is a variable."""
        mod = A.Module()
        stmts: List[A.Stmt] = []
        self.skip_newlines()
        while self.cur.kind != TokenKind.EOF:
            word = self.cur.kind == TokenKind.IDENT
            after = self.peek(1).kind
            if (self.cur.kind in _DEFINITION_KEYWORDS
                    or word and after == TokenKind.COLON and self.cur.value.isupper()
                    or word and after == TokenKind.IDENT and self.cur.value in ("trait", "impl")
                    or word and self.cur.value == "pub" and (
                        after == TokenKind.IDENT or after in _DEFINITION_KEYWORDS)):
                self._parse_definition(mod)
            elif not self._match_pass():
                stmt = self.parse_stmt()
                if isinstance(stmt, A.ExprStmt) and not isinstance(stmt.expr, A.SpawnExpr):
                    stmt.show = True
                stmts.append(stmt)
            self.skip_newlines()
        return mod, stmts

    def _parse_definition(self, mod: A.Module) -> None:
        if self._at_word("pub") and self.peek(1).kind != TokenKind.COLON:
            mod.public.append(self._parse_pub())
        if self.cur.kind in (TokenKind.KW_IMPORT, TokenKind.KW_FROM):
            if mod.functions or mod.type_aliases or mod.classes or mod.constants or mod.enums or (
                    mod.traits or mod.impls):
                raise ParserError(
                    "import must appear before any 'def', 'type', 'class', 'enum', 'trait', 'impl', or constant",
                    self.cur.line,
                    self.cur.col,
                    max(1, len(self.cur.value)),
                )
            mod.imports.append(self.parse_import())
        elif self.cur.kind == TokenKind.KW_DEF:
            mod.functions.append(self.parse_func_def())
        elif self.cur.kind == TokenKind.KW_EXTERN:
            mod.functions.append(self.parse_extern_def())
        elif self.cur.kind == TokenKind.KW_TYPE:
            mod.type_aliases.append(self.parse_type_alias())
        elif self.cur.kind == TokenKind.KW_CLASS:
            cdef = self.parse_class_def()
            mod.classes.append(cdef)
            mod.functions.extend(cdef.method_defs)
        elif self.cur.kind == TokenKind.KW_ENUM:
            mod.enums.append(self.parse_enum_def())
        elif self._at_word("trait") and self.peek(1).kind == TokenKind.IDENT:
            mod.traits.append(self.parse_trait_def())
        elif self._at_word("impl") and self.peek(1).kind == TokenKind.IDENT:
            impl = self.parse_impl_def()
            mod.impls.append(impl)
            mod.functions.extend(impl.methods)
        elif self.cur.kind == TokenKind.IDENT and self.peek(1).kind == TokenKind.COLON:
            mod.constants.append(self.parse_const_def())
        else:
            raise ParserError(
                "expected 'import', 'def', 'extern', 'type', 'class', 'enum', 'trait', 'impl', or a constant at module level",
                self.cur.line,
                self.cur.col,
                max(1, len(self.cur.value)),
            )

    def _parse_pub(self) -> str:
        """The `pub` before a definition (spec 117); returns the name defined."""
        self.eat(TokenKind.IDENT, "'pub'")
        t = self.cur
        if t.kind in (TokenKind.KW_IMPORT, TokenKind.KW_FROM):
            raise ParserError("an import cannot be `pub`", t.line, t.col, len(t.value))
        if self._at_word("impl") and self.peek(1).kind == TokenKind.IDENT:
            raise ParserError("an impl cannot be `pub`; it is visible wherever its trait and its type are",
                              t.line, t.col, len(t.value))
        # The name follows the keyword, and `extern` has a string and `def` before it.
        at = {TokenKind.KW_EXTERN: 3, TokenKind.IDENT: 1 if self._at_word("trait") else 0}.get(t.kind, 1)
        if t.kind == TokenKind.IDENT and at == 1 and self.peek(1).kind == TokenKind.COLON:
            at = 0   # a constant with the name `trait`
        return self.peek(at).value

    # ------- imports -------
    def parse_import(self) -> A.Import:
        if self.cur.kind == TokenKind.KW_FROM:
            return self._parse_from_import()
        # Plain `import [IDENT .] IDENT [as IDENT] NEWLINE`.
        kw = self.eat(TokenKind.KW_IMPORT, "'import'")
        package, name = self._parse_module_name("module name after 'import'")
        alias = None
        if self.match(TokenKind.KW_AS):
            alias = self.eat(TokenKind.IDENT, "alias after 'as'").value
        self.eat(TokenKind.NEWLINE)
        return A.Import(name, alias, None, kw.line, kw.col, package, name)

    def _parse_module_name(self, what: str) -> "tuple[Optional[str], str]":
        """`geo` or, for a module of a dependency, `shapes.geo` (spec 106)."""
        first = self.eat(TokenKind.IDENT, what).value
        if not self.match(TokenKind.DOT):
            return None, first
        return first, self.eat(TokenKind.IDENT, "module name after '.'").value

    def _parse_from_import(self) -> A.Import:
        # `from [IDENT .] IDENT import IDENT [as IDENT] { ',' IDENT [as IDENT] }`
        kw = self.eat(TokenKind.KW_FROM, "'from'")
        package, module = self._parse_module_name("module name after 'from'")
        self.eat(TokenKind.KW_IMPORT, "'import' after module name")
        names: List[tuple] = [self._parse_import_name()]
        while self.match(TokenKind.COMMA):
            names.append(self._parse_import_name())
        self.eat(TokenKind.NEWLINE)
        return A.Import(module, None, names, kw.line, kw.col, package, module)

    def _parse_import_name(self) -> tuple:
        """Parse `IDENT [as IDENT]`, returning (name, alias|None)."""
        name_tok = self.eat(TokenKind.IDENT, "imported name")
        alias = None
        if self.match(TokenKind.KW_AS):
            alias = self.eat(TokenKind.IDENT, "alias after 'as'").value
        return (name_tok.value, alias)

    # ------- type aliases -------
    def parse_type_alias(self) -> A.TypeAlias:
        kw = self.eat(TokenKind.KW_TYPE, "'type'")
        name_tok = self.eat(TokenKind.IDENT, "type alias name")
        self.eat(TokenKind.ASSIGN, "'=' in type alias")
        target = self.parse_type()
        self.eat(TokenKind.NEWLINE)
        return A.TypeAlias(name_tok.value, target, kw.line, kw.col)

    # ------- module constants (spec 35) -------
    def parse_const_def(self) -> A.ConstDef:
        name_tok = self.eat(TokenKind.IDENT)
        self.eat(TokenKind.COLON)
        ty = self.parse_type()
        self.eat(TokenKind.ASSIGN, "'=' in constant definition")
        value = self.parse_expr()
        self.eat(TokenKind.NEWLINE)
        return A.ConstDef(name_tok.value, ty, value, name_tok.line, name_tok.col)

    # ------- records (spec 20) -------
    def parse_class_def(self) -> A.ClassDef:
        kw = self.eat(TokenKind.KW_CLASS, "'class'")
        name_tok = self.eat(TokenKind.IDENT, "class name")
        type_params = self._parse_type_params()
        self.eat(TokenKind.COLON, "':' to start class body")
        self.eat(TokenKind.NEWLINE)
        self.eat(TokenKind.INDENT, "indented block of fields")
        fields: List[A.FieldDecl] = []
        methods: List[str] = []
        statics: List[str] = []
        method_defs: List[A.FuncDef] = []
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            if self._match_pass():
                continue
            if self.cur.kind == TokenKind.KW_DEF:
                fdef, is_static = self._parse_method(name_tok.value, type_params=type_params)
                (statics if is_static else methods).append(fdef.name.split(".", 1)[1])
                method_defs.append(fdef)
                continue
            f_tok = self.eat(TokenKind.IDENT, "field name")
            self.eat(TokenKind.COLON, "':' after field name")
            ty = self.parse_type()
            default = self.parse_expr() if self.match(TokenKind.ASSIGN) else None
            self.eat(TokenKind.NEWLINE)
            fields.append(A.FieldDecl(f_tok.value, ty, f_tok.line, f_tok.col, default))
        self.eat(TokenKind.DEDENT)
        self._check_default_order(fields, "field")
        return A.ClassDef(name_tok.value, fields, kw.line, kw.col,
                          methods=methods, method_defs=method_defs, statics=statics, type_params=type_params)

    # ------- traits (spec 109) -------
    def _at_word(self, word: str) -> bool:
        return self.cur.kind == TokenKind.IDENT and self.cur.value == word

    def parse_trait_def(self) -> A.TraitDef:
        kw = self.eat(TokenKind.IDENT, "'trait'")
        name_tok = self.eat(TokenKind.IDENT, "trait name")
        required: List[str] = []
        methods = self._parse_trait_body(name_tok.value, required)
        return A.TraitDef(name_tok.value, methods, required, kw.line, kw.col)

    def parse_impl_def(self) -> A.ImplDef:
        kw = self.eat(TokenKind.IDENT, "'impl'")
        trait = self._parse_trait_name()
        self.eat(TokenKind.KW_FOR, "'for' after the trait name")
        ty = self.parse_type()
        return A.ImplDef(trait, ty, self._parse_trait_body("impl", None), kw.line, kw.col)

    def _parse_trait_name(self) -> A.TypeName:
        tok = self.eat(TokenKind.IDENT, "trait name")
        if self.match(TokenKind.DOT):
            return A.TypeName(self.eat(TokenKind.IDENT, "trait name after '.'").value, tok.line, tok.col, tok.value)
        return A.TypeName(tok.value, tok.line, tok.col)

    def _parse_trait_body(self, owner: str, required: Optional[List[str]]) -> List[A.FuncDef]:
        """The methods of a trait or an impl. In a trait, a method without a
        body is one that every impl must have; its name goes to `required`."""
        self.eat(TokenKind.COLON, "':' to start the body")
        self.eat(TokenKind.NEWLINE)
        self.eat(TokenKind.INDENT, "indented block of methods")
        methods: List[A.FuncDef] = []
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            if self._match_pass():
                continue
            fdef, is_static = self._parse_method(owner, "Self", required)
            name = fdef.name.split(".", 1)[1]
            if is_static:
                raise ParserError(f"method `{name}` of a trait must take `self`", fdef.line, fdef.col, 3)
            self._reject_variadic(fdef.params, "a method of a trait")
            for p in fdef.params:
                if p.default is not None:
                    raise ParserError("a method of a trait cannot have default arguments", p.line, p.col, len(p.name))
            if any(m.name == fdef.name for m in methods):
                raise ParserError(f"duplicate method `{name}`", fdef.line, fdef.col, 3)
            methods.append(fdef)
        self.eat(TokenKind.DEDENT)
        return methods

    # ------- enums (spec 77) -------
    def parse_enum_def(self) -> A.EnumDef:
        kw = self.eat(TokenKind.KW_ENUM, "'enum'")
        name_tok = self.eat(TokenKind.IDENT, "enum name")
        type_params = self._parse_type_params()
        self.eat(TokenKind.COLON, "':' to start enum body")
        self.eat(TokenKind.NEWLINE)
        self.eat(TokenKind.INDENT, "indented block of variants")
        variants: List[str] = []
        payloads: List[List[A.TypeExpr]] = []
        pos: List[tuple] = []
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            v_tok = self.eat(TokenKind.IDENT, "variant name")
            if v_tok.value in variants:
                raise ParserError(f"duplicate variant `{v_tok.value}` in enum {name_tok.value}",
                                  v_tok.line, v_tok.col, len(v_tok.value))
            variants.append(v_tok.value)
            pos.append((v_tok.line, v_tok.col))
            payload: List[A.TypeExpr] = []
            if self.match(TokenKind.LPAREN):
                # `Variant(T1, ...)` carries values (spec 87).
                payload.append(self.parse_type())
                while self.match(TokenKind.COMMA) and self.cur.kind != TokenKind.RPAREN:
                    payload.append(self.parse_type())
                self.eat(TokenKind.RPAREN, "')' after the variant's types")
            payloads.append(payload)
            self.eat(TokenKind.NEWLINE)
        self.eat(TokenKind.DEDENT)
        return A.EnumDef(name_tok.value, variants, kw.line, kw.col, pos, payloads, type_params)

    def _parse_method(self, class_name: str, self_type: Optional[str] = None,
                      bodiless: Optional[List[str]] = None,
                      type_params: Optional[List[A.TypeParam]] = None) -> "tuple[A.FuncDef, bool]":
        """`def m(self, params) -> R:` in a class body, lowered to a function
        `Class.m` with `self: Class` as its first parameter (spec 33). Without
        `self` it is static (spec 98); the second result says so. The body may
        be missing if `bodiless` is given, and the name is then added to it.
        `type_params` are those of the class (spec 115)."""
        kw = self.eat(TokenKind.KW_DEF, "'def'")
        name_tok = self.eat(TokenKind.IDENT, "method name")
        self._reject_type_params("a method")
        self.eat(TokenKind.LPAREN, "'('")
        self_tok = self.cur
        is_static = not (self_tok.kind == TokenKind.IDENT and self_tok.value == "self")
        params: List[A.Param] = []
        if not is_static:
            self.i += 1
            params.append(A.Param(
                "self", A.TypeName(self_type or class_name, self_tok.line, self_tok.col, args=[
                    A.TypeName(p.name, self_tok.line, self_tok.col) for p in type_params or []]),
                self_tok.line, self_tok.col,
            ))
        elif self.cur.kind != TokenKind.RPAREN:
            params.append(self.parse_param())
        while params and self._next_item(TokenKind.RPAREN):
            params.append(self.parse_param())
        self.eat(TokenKind.RPAREN, "')'")
        self._check_default_order(params)
        self._reject_variadic(params[:-1], "a parameter list, except at its end,")
        self.eat(TokenKind.ARROW, "'->' after parameter list")
        ret_ty = self.parse_type()
        body: List[A.Stmt] = []
        if bodiless is not None and self.match(TokenKind.NEWLINE):
            bodiless.append(name_tok.value)
        else:
            self.eat(TokenKind.COLON, "':' to start method body")
            self.eat(TokenKind.NEWLINE)
            body = self.parse_block()
        return A.FuncDef(f"{class_name}.{name_tok.value}", params, ret_ty, body, kw.line, kw.col,
                         type_params=list(type_params or [])), is_static

    # ------- function definitions -------
    def parse_func_def(self) -> A.FuncDef:
        kw = self.eat(TokenKind.KW_DEF, "'def'")
        name_tok = self.eat(TokenKind.IDENT, "function name")
        type_params = self._parse_type_params()
        self.eat(TokenKind.LPAREN, "'('")
        params: List[A.Param] = []
        if self.cur.kind != TokenKind.RPAREN:
            params.append(self.parse_param())
            while self._next_item(TokenKind.RPAREN):
                params.append(self.parse_param())
        self.eat(TokenKind.RPAREN, "')'")
        self._check_default_order(params)
        self._reject_variadic(params[:-1], "a parameter list, except at its end,")
        self.eat(TokenKind.ARROW, "'->' after parameter list")
        ret_ty = self.parse_type()
        self.eat(TokenKind.COLON, "':' to start function body")
        self.eat(TokenKind.NEWLINE)
        body = self.parse_block()
        return A.FuncDef(name_tok.value, params, ret_ty, body, kw.line, kw.col, type_params=type_params)

    def _reject_type_params(self, what: str) -> None:
        if self.cur.kind == TokenKind.LBRACK:
            raise ParserError(f"{what} cannot have type parameters; only a top-level function, a class, or an enum can",
                              self.cur.line, self.cur.col, 1)

    def _parse_type_params(self) -> List[A.TypeParam]:
        """`[T, U: Trait]` after the name of a function (spec 108), a class, or
        an enum (spec 115), if it is there."""
        if self.cur.kind != TokenKind.LBRACK:
            return []
        self.i += 1
        names: List[A.TypeParam] = []
        while True:
            tok = self.eat(TokenKind.IDENT, "type parameter name")
            if any(p.name == tok.value for p in names):
                raise ParserError(f"duplicate type parameter `{tok.value}`", tok.line, tok.col, len(tok.value))
            bounds: List[A.TypeName] = []
            if self.match(TokenKind.COLON):
                bounds.append(self._parse_trait_name())
                while self.match(TokenKind.PLUS):
                    bounds.append(self._parse_trait_name())
            names.append(A.TypeParam(tok.value, tok.line, tok.col, bounds))
            if not self._next_item(TokenKind.RBRACK):
                break
        self.eat(TokenKind.RBRACK, "']' after the type parameters")
        return names

    def parse_extern_def(self) -> A.FuncDef:
        """`extern "c" def name(p: T, ...) -> R [as "symbol"]` (spec 81): a C
        function declaration. With a `:` and a body, a function of this
        program that C can call (spec 130). With "asm", its body is
        instructions (spec 132)."""
        kw = self.eat(TokenKind.KW_EXTERN, "'extern'")
        abi = self.eat(TokenKind.STRING, "'\"c\"' after extern")
        if abi.value not in ("c", "asm"):
            raise ParserError(f'unsupported ABI "{abi.value}"; only extern "c" and extern "asm" are supported',
                              abi.line, abi.col, len(abi.value) + 2)
        if self.cur.kind != TokenKind.KW_DEF:
            raise ParserError('expected \'def\' after extern', self.cur.line, self.cur.col,
                              max(1, len(self.cur.value)))
        name_tok = self.peek(1)
        self.i += 1  # `def`
        self.eat(TokenKind.IDENT, "function name")
        self._reject_type_params("an extern function")
        self.eat(TokenKind.LPAREN, "'('")
        params: List[A.Param] = []
        if self.cur.kind != TokenKind.RPAREN:
            params.append(self.parse_param())
            while self._next_item(TokenKind.RPAREN):
                params.append(self.parse_param())
        self.eat(TokenKind.RPAREN, "')'")
        self._reject_variadic(params, "an extern function")
        for prm in params:
            if prm.default is not None:
                raise ParserError("an extern function cannot have default values",
                                  prm.line, prm.col, len(prm.name))
        self.eat(TokenKind.ARROW, "'->' after parameter list")
        ret_ty = self.parse_type()
        if abi.value == "asm":
            self.eat(TokenKind.COLON, "':' and instructions")
            self.eat(TokenKind.NEWLINE)
            return A.FuncDef(name_tok.value, params, ret_ty, [], kw.line, kw.col, asm=self._parse_instructions())
        symbol = name_tok.value
        if self.match(TokenKind.KW_AS):
            symbol = self.eat(TokenKind.STRING, "C symbol name (a string) after 'as'").value
        exported = self.match(TokenKind.COLON) is not None
        self.eat(TokenKind.NEWLINE)
        body = self.parse_block() if exported else []
        return A.FuncDef(name_tok.value, params, ret_ty, body, kw.line, kw.col, extern_symbol=symbol,
                         exported=exported)

    def _parse_instructions(self) -> List[A.StringLit]:
        lines = []
        for stmt in self.parse_block():
            if not isinstance(stmt, A.ExprStmt) or not isinstance(stmt.expr, A.StringLit):
                raise ParserError('the body of an extern "asm" function is strings with instructions',
                                  stmt.line, stmt.col, 1)
            lines.append(stmt.expr)
        if not lines:
            raise ParserError('the body of an extern "asm" function is strings with instructions',
                              self.cur.line, self.cur.col, 1)
        return lines

    @staticmethod
    def _check_default_order(params: "List[A.Param] | List[A.FieldDecl]", what: str = "parameter") -> None:
        seen_default = False
        for p in params:
            if p.default is not None:
                seen_default = True
            elif seen_default and not getattr(p, "variadic", False):
                raise ParserError(f"a {what} without a default follows one with a default",
                                  p.line, p.col, len(p.name))

    def parse_param(self) -> A.Param:
        variadic = self.match(TokenKind.STAR) is not None
        name_tok = self.eat(TokenKind.IDENT, "parameter name")
        self.eat(TokenKind.COLON, "':' after parameter name")
        ty = self.parse_type()
        default: Optional[A.Expr] = None
        if self.match(TokenKind.ASSIGN):
            # A constant expression (specs 41 and 97), inserted at each call
            # that omits the argument.
            default = self.parse_expr()
        if variadic:
            if default is not None:
                raise ParserError(f"`*{name_tok.value}` cannot have a default; it is an empty list without arguments",
                                  name_tok.line, name_tok.col, len(name_tok.value))
            ty = A.TypeList(ty, name_tok.line, name_tok.col)
        return A.Param(name_tok.value, ty, name_tok.line, name_tok.col, default=default, variadic=variadic)

    @staticmethod
    def _reject_variadic(params: List[A.Param], what: str) -> None:
        for p in params:
            if p.variadic:
                raise ParserError(f"{what} cannot have a `*` parameter", p.line, p.col, len(p.name))

    def _parse_type_args(self) -> List[A.TypeExpr]:
        """`[A, B]` after the name of a generic type (spec 115), if it is there."""
        if not self.match(TokenKind.LBRACK):
            return []
        args = [self.parse_type()]
        while self._next_item(TokenKind.RBRACK):
            args.append(self.parse_type())
        self.eat(TokenKind.RBRACK, "']' after the type arguments")
        return args

    def parse_type(self) -> A.TypeExpr:
        t = self.cur
        kind_to_name = {
            TokenKind.KW_INT: "int",
            TokenKind.KW_FLOAT: "float",
            TokenKind.KW_BOOL: "bool",
            TokenKind.KW_STRING: "string",
            TokenKind.KW_BYTES: "Bytes",
            TokenKind.KW_VOID: "void",
        }
        if t.kind in kind_to_name:
            self.i += 1
            return A.TypeName(kind_to_name[t.kind], t.line, t.col)
        if t.kind == TokenKind.KW_FUTURE:
            self.i += 1
            self.eat(TokenKind.LBRACK, "'[' after Future")
            inner = self.parse_type()
            self.eat(TokenKind.RBRACK, "']' to close Future[...]")
            return A.TypeFuture(inner, t.line, t.col)
        if t.kind == TokenKind.KW_LIST:
            self.i += 1
            self.eat(TokenKind.LBRACK, "'[' after List")
            if self.cur.kind == TokenKind.KW_INT and self.peek(1).kind == TokenKind.RBRACK:
                self.i += 2  # `int` `]`
                return A.TypeName("List[int]", t.line, t.col)
            elem = self.parse_type()
            self.eat(TokenKind.RBRACK, "']' to close List[...]")
            return A.TypeList(elem, t.line, t.col)
        if t.kind == TokenKind.KW_OPTION:
            self.i += 1
            self.eat(TokenKind.LBRACK, "'[' after Option")
            if self.cur.kind == TokenKind.KW_INT and self.peek(1).kind == TokenKind.RBRACK:
                self.i += 2
                return A.TypeName("Option[int]", t.line, t.col)
            inner = self.parse_type()
            self.eat(TokenKind.RBRACK, "']' to close Option[...]")
            return A.TypeOption(inner, t.line, t.col)
        if t.kind == TokenKind.KW_RESULT:
            self.i += 1
            self.eat(TokenKind.LBRACK, "'[' after Result")
            ok = self.parse_type()
            self.eat(TokenKind.COMMA, "',' between Result type arguments")
            err = self.parse_type()
            self.match(TokenKind.COMMA)  # trailing comma
            self.eat(TokenKind.RBRACK, "']' to close Result[...]")
            if (isinstance(ok, A.TypeName) and ok.name == "int" and ok.module is None
                    and isinstance(err, A.TypeName) and err.name == "int" and err.module is None):
                return A.TypeName("Result[int, int]", t.line, t.col)
            return A.TypeResult(ok, err, t.line, t.col)
        # `Callable[[P1, ...], R]` (spec 21). `Callable` is not a keyword; it is
        # only special in type position.
        # `Channel[T]` (spec 44).
        if t.kind == TokenKind.IDENT and t.value == "Channel" and self.peek(1).kind == TokenKind.LBRACK:
            self.i += 2
            elem = self.parse_type()
            self.eat(TokenKind.RBRACK, "']' to close Channel[...]")
            return A.TypeChannel(elem, t.line, t.col)
        # `tuple[T1, ..., Tn]` / `Tuple[...]` (spec 37).
        if t.kind == TokenKind.IDENT and t.value in ("tuple", "Tuple") and self.peek(1).kind == TokenKind.LBRACK:
            self.i += 2
            elems: List[A.TypeExpr] = [self.parse_type()]
            while self._next_item(TokenKind.RBRACK):
                elems.append(self.parse_type())
            self.eat(TokenKind.RBRACK, "']' to close tuple[...]")
            if len(elems) < 2:
                raise ParserError("a tuple type needs at least two elements", t.line, t.col, len(t.value))
            return A.TypeTuple(elems, t.line, t.col)
        # `ptr[T]` (spec 81): an opaque C pointer; special only in type position.
        if t.kind == TokenKind.IDENT and t.value == "ptr" and self.peek(1).kind == TokenKind.LBRACK:
            self.i += 2
            elem = self.parse_type()
            self.eat(TokenKind.RBRACK, "']' to close ptr[...]")
            return A.TypePtr(elem, t.line, t.col)
        # `Dict[K, V]` (spec 31); like Callable, special only in type position.
        if t.kind == TokenKind.IDENT and t.value == "Dict" and self.peek(1).kind == TokenKind.LBRACK:
            self.i += 2  # `Dict` `[`
            key = self.parse_type()
            self.eat(TokenKind.COMMA, "',' between Dict type arguments")
            value = self.parse_type()
            self.match(TokenKind.COMMA)  # trailing comma
            self.eat(TokenKind.RBRACK, "']' to close Dict[...]")
            return A.TypeDict(key, value, t.line, t.col)
        if t.kind == TokenKind.IDENT and t.value == "Callable" and self.peek(1).kind == TokenKind.LBRACK:
            self.i += 1
            self.eat(TokenKind.LBRACK, "'[' after Callable")
            self.eat(TokenKind.LBRACK, "'[' to start the parameter type list")
            params: List[A.TypeExpr] = []
            if self.cur.kind != TokenKind.RBRACK:
                params.append(self.parse_type())
                while self._next_item(TokenKind.RBRACK):
                    params.append(self.parse_type())
            self.eat(TokenKind.RBRACK, "']' to close the parameter type list")
            self.eat(TokenKind.COMMA, "',' before the return type")
            ret = self.parse_type()
            self.match(TokenKind.COMMA)  # trailing comma
            self.eat(TokenKind.RBRACK, "']' to close Callable[...]")
            return A.TypeCallable(params, ret, t.line, t.col)
        if t.kind == TokenKind.IDENT:
            self.i += 1
            if self.cur.kind == TokenKind.DOT:
                self.i += 1  # consume '.'
                name = self.eat(TokenKind.IDENT, "class name after '.'")
                return A.TypeName(name.value, t.line, t.col, module=t.value, args=self._parse_type_args())
            return A.TypeName(t.value, t.line, t.col, args=self._parse_type_args())
        raise ParserError(
            f"expected type, got {t.kind.name}", t.line, t.col, max(1, len(t.value))
        )

    # ------- blocks and statements -------
    def parse_block(self) -> List[A.Stmt]:
        self.eat(TokenKind.INDENT, "indented block")
        stmts: List[A.Stmt] = []
        passed = False
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.EOF:
                raise ParserError(
                    "unexpected end of file inside block",
                    self.cur.line,
                    self.cur.col,
                )
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            if self._match_pass():
                passed = True
                continue
            stmts.append(self.parse_stmt())
        self.eat(TokenKind.DEDENT)
        if not stmts and not passed:
            raise ParserError("empty block", self.cur.line, self.cur.col)
        return stmts

    def _match_pass(self) -> bool:
        """Consume a line that is exactly `pass` (spec 101). It leaves nothing
        in the AST; `pass` stays usable as a name."""
        if (self.cur.kind == TokenKind.IDENT and self.cur.value == "pass"
                and self.peek(1).kind == TokenKind.NEWLINE):
            self.i += 2
            return True
        return False

    def parse_stmt(self) -> A.Stmt:
        t = self.cur
        if t.kind == TokenKind.KW_DEF:
            fdef = self.parse_func_def()
            if fdef.type_params:
                raise ParserError("a nested function cannot have type parameters; "
                                  "only a top-level function, a class, or an enum can",
                                  fdef.type_params[0].line, fdef.type_params[0].col, 1)
            self._reject_variadic(fdef.params, "a nested function")
            if any(p.default is not None for p in fdef.params):
                raise ParserError("a nested function cannot have default arguments",
                                  fdef.line, fdef.col, 3)
            return A.LocalFunc(fdef, t.line, t.col)
        if t.kind == TokenKind.KW_RETURN:
            return self.parse_return()
        if t.kind == TokenKind.KW_IF:
            return self.parse_if()
        if t.kind == TokenKind.KW_WHILE:
            return self.parse_while()
        if t.kind == TokenKind.KW_BREAK:
            kw = self.eat(TokenKind.KW_BREAK)
            self.eat(TokenKind.NEWLINE)
            return A.Break(kw.line, kw.col)
        if t.kind == TokenKind.KW_CONTINUE:
            kw = self.eat(TokenKind.KW_CONTINUE)
            self.eat(TokenKind.NEWLINE)
            return A.Continue(kw.line, kw.col)
        if t.kind == TokenKind.KW_FOR:
            return self.parse_for()
        if t.kind == TokenKind.KW_MATCH:
            return self.parse_match()
        if (t.kind == TokenKind.IDENT and t.value == "select"
                and self.peek(1).kind == TokenKind.COLON and self.peek(2).kind == TokenKind.NEWLINE):
            return self.parse_select()
        if t.kind == TokenKind.KW_ASSERT:
            return self.parse_assert()
        if t.kind == TokenKind.KW_DEFER:
            kw = self.eat(TokenKind.KW_DEFER)
            inner = self.parse_expr_stmt()
            if not isinstance(inner, A.ExprStmt) or not isinstance(inner.expr, (A.Call, A.CallValue)):
                raise ParserError("defer must be followed by a call", kw.line, kw.col, 5)
            return A.Defer(inner, kw.line, kw.col)
        if t.kind == TokenKind.KW_WITH:
            kw = self.eat(TokenKind.KW_WITH)
            expr = self.parse_expr()
            var: Optional[str] = None
            if self.match(TokenKind.KW_AS):
                var = self.eat(TokenKind.IDENT, "name after 'as'").value
            self.eat(TokenKind.COLON, "':' after with header")
            self.eat(TokenKind.NEWLINE)
            body = self.parse_block()
            return A.With(expr, var, body, kw.line, kw.col)
        # IDENT followed by ':'  => var_decl
        # IDENT followed by '='  => assignment
        if t.kind == TokenKind.IDENT:
            nxt = self.peek(1).kind
            if nxt == TokenKind.COMMA:
                # `a, b = e` (spec 37).
                names = [self.eat(TokenKind.IDENT).value]
                while self.match(TokenKind.COMMA):
                    names.append(self.eat(TokenKind.IDENT, "name in unpacking").value)
                self.eat(TokenKind.ASSIGN, "'=' after unpacking targets")
                value = self._parse_expr_or_tuple()
                self.eat(TokenKind.NEWLINE)
                return A.TupleAssign(names, value, t.line, t.col)
            if nxt == TokenKind.COLON:
                return self.parse_var_decl()
            if nxt == TokenKind.ASSIGN:
                return self.parse_assign()
            if nxt in self._COMPOUND_OPS:
                # `x OP= e` -> `x = x OP e` (spec 27).
                name_tok = self.eat(TokenKind.IDENT)
                op = self._COMPOUND_OPS[self.cur.kind]
                self.i += 1
                value = self.parse_expr()
                self.eat(TokenKind.NEWLINE)
                target = A.Name(name_tok.value, name_tok.line, name_tok.col)
                return A.Assign(
                    name_tok.value,
                    A.BinOp(op, target, value, name_tok.line, name_tok.col),
                    name_tok.line, name_tok.col,
                )
        # else: expression statement
        return self.parse_expr_stmt()

    def parse_return(self) -> A.Return:
        kw = self.eat(TokenKind.KW_RETURN)
        if self.cur.kind == TokenKind.NEWLINE:
            self.eat(TokenKind.NEWLINE)
            return A.Return(None, kw.line, kw.col)
        if self.cur.kind == TokenKind.KW_MATCH:
            return A.Return(self._parse_value(), kw.line, kw.col)
        expr = self._parse_expr_or_tuple()
        self.eat(TokenKind.NEWLINE)
        return A.Return(expr, kw.line, kw.col)

    def _parse_expr_or_tuple(self) -> A.Expr:
        """An expression, or `e1, e2, ...` as a tuple (spec 37)."""
        first = self.parse_expr()
        if self.cur.kind != TokenKind.COMMA:
            return first
        elems = [first]
        while self.match(TokenKind.COMMA):
            elems.append(self.parse_expr())
        return A.TupleLit(elems, first.line, first.col)

    def parse_assert(self) -> A.Assert:
        kw = self.eat(TokenKind.KW_ASSERT)
        cond = self.parse_expr()
        msg: Optional[A.Expr] = None
        if self.match(TokenKind.COMMA):
            msg = self.parse_expr()
        self.eat(TokenKind.NEWLINE)
        return A.Assert(cond, msg, kw.line, kw.col)

    def parse_if(self) -> A.Stmt:
        """An `if` or `elif` with what follows it; an `elif` becomes a nested
        If inside else_body."""
        kw = self.toks[self.i]
        self.i += 1
        arm = self._parse_case_header() if self.cur.kind == TokenKind.KW_CASE else None
        cond = self.parse_expr()
        self.eat(TokenKind.COLON, f"':' after {kw.value} condition")
        self.eat(TokenKind.NEWLINE)
        then_body = self.parse_block()
        else_body: List[A.Stmt] = []
        if self.cur.kind == TokenKind.KW_ELIF:
            else_body = [self.parse_if()]
        elif self.cur.kind == TokenKind.KW_ELSE:
            self.eat(TokenKind.KW_ELSE)
            self.eat(TokenKind.COLON, "':' after else")
            self.eat(TokenKind.NEWLINE)
            else_body = self.parse_block()
        if arm is not None:
            return self._case_or_else(kw, arm, cond, then_body, else_body)
        return A.If(cond, then_body, else_body, kw.line, kw.col)

    def _parse_case_header(self) -> A.MatchArm:
        """`case PATTERN =` after `if`, `elif` or `while` (spec 96)."""
        arm = self._parse_case_pattern()
        self.eat(TokenKind.ASSIGN, "'=' after the pattern")
        return arm

    @staticmethod
    def _case_or_else(kw: Token, arm: A.MatchArm, value: A.Expr, body: List[A.Stmt],
                      other: List[A.Stmt]) -> A.ValueMatch:
        """`match value:` with `arm` running `body`, and `case _:` running `other`."""
        arm.body = body
        return A.ValueMatch(value, [arm, A.MatchArm([], None, other, kw.line, kw.col)],
                            kw.line, kw.col, header=kw.value)

    def parse_while(self) -> A.While:
        kw = self.eat(TokenKind.KW_WHILE)
        arm = self._parse_case_header() if self.cur.kind == TokenKind.KW_CASE else None
        cond = self.parse_expr()
        self.eat(TokenKind.COLON, "':' after while condition")
        self.eat(TokenKind.NEWLINE)
        body = self.parse_block()
        if arm is not None:
            body = [self._case_or_else(kw, arm, cond, body, [A.Break(kw.line, kw.col)])]
            cond = A.BoolLit(True, kw.line, kw.col)
        return A.While(cond, body, kw.line, kw.col)

    def parse_for(self) -> A.Stmt:
        kw = self.eat(TokenKind.KW_FOR)
        var_tok = self.eat(TokenKind.IDENT, "loop variable name")
        names = [var_tok.value]
        while self.match(TokenKind.COMMA):
            names.append(self.eat(TokenKind.IDENT, "loop variable name").value)
        self.eat(TokenKind.KW_IN, "'in' after for variable")
        if not (
            self.cur.kind == TokenKind.IDENT
            and self.cur.value == "range"
            and self.peek(1).kind == TokenKind.LPAREN
        ):
            # `for x in <list or string>` (spec 29).
            iterable = self.parse_expr()
            self.eat(TokenKind.COLON, "':' after for header")
            self.eat(TokenKind.NEWLINE)
            body = self.parse_block()
            return A.ForEach(names, iterable, body, kw.line, kw.col)
        if len(names) > 1:
            raise ParserError("range() gives one value at a time; it cannot be unpacked", kw.line, kw.col)
        start, stop, step = self._parse_range(kw)
        self.eat(TokenKind.COLON, "':' after for header")
        self.eat(TokenKind.NEWLINE)
        body = self.parse_block()
        return A.For(var_tok.value, start, stop, step, body, kw.line, kw.col)

    def _parse_comprehension(self, elem: A.Expr, lb: Token) -> A.ListComp:
        """`for a, b in iterable [if cond]]` after the element (spec 102)."""
        kw = self.eat(TokenKind.KW_FOR)
        names = [self.eat(TokenKind.IDENT, "loop variable name").value]
        while self.match(TokenKind.COMMA):
            names.append(self.eat(TokenKind.IDENT, "loop variable name").value)
        self.eat(TokenKind.KW_IN, "'in' after for variable")
        iterable: A.Expr
        if (self.cur.kind == TokenKind.IDENT and self.cur.value == "range"
                and self.peek(1).kind == TokenKind.LPAREN):
            if len(names) > 1:
                raise ParserError("range() gives one value at a time; it cannot be unpacked", kw.line, kw.col)
            iterable = A.RangeExpr(*self._parse_range(kw), kw.line, kw.col)
        else:
            iterable = self.parse_or()   # not a ternary: `if` starts the filter
        cond = self.parse_or() if self.match(TokenKind.KW_IF) else None
        if self.cur.kind == TokenKind.KW_FOR:
            raise ParserError("a comprehension has one `for`; use a loop for more",
                              self.cur.line, self.cur.col, 3)
        if self.cur.kind == TokenKind.KW_IF:
            raise ParserError("a comprehension has one `if`; join the conditions with `and`",
                              self.cur.line, self.cur.col, 2)
        self.eat(TokenKind.RBRACK, "']' to close the comprehension")
        loop = A.ForEach(names, iterable, [A.CompAppend(elem, cond, lb.line, lb.col)], kw.line, kw.col)
        return A.ListComp(elem, cond, loop, lb.line, lb.col)

    def _parse_range(self, kw: Token) -> "tuple[A.Expr, A.Expr, A.Expr]":
        """`range(...)` in a `for`, as (start, stop, step)."""
        self.i += 1  # consume `range`
        self.eat(TokenKind.LPAREN, "'(' after range")
        args: List[A.Expr] = []
        if self.cur.kind != TokenKind.RPAREN:
            args.append(self.parse_expr())
            while self._next_item(TokenKind.RPAREN):
                args.append(self.parse_expr())
        self.eat(TokenKind.RPAREN, "')' to close range")
        if not (1 <= len(args) <= 3):
            raise ParserError(
                "range() takes 1 to 3 arguments",
                kw.line, kw.col,
            )
        # Fill defaults: range(stop) / range(start, stop) / range(start, stop, step)
        if len(args) == 1:
            start: A.Expr = A.IntLit(0, kw.line, kw.col)
            stop = args[0]
        else:
            start = args[0]
            stop = args[1]
        if len(args) == 3:
            step: A.Expr = args[2]
        else:
            step = A.IntLit(1, kw.line, kw.col)
        return start, stop, step

    def _parse_value(self) -> A.Expr:
        """What stands after `=` or `return`, to the end of the line, or a
        `match` with a value for each case (spec 110)."""
        if self.cur.kind != TokenKind.KW_MATCH:
            value = self.parse_expr()
            self.eat(TokenKind.NEWLINE)
            return value
        t = self.cur
        m = self.parse_match(gives_value=True)
        return A.MatchExpr(m, t.line, t.col)

    def _parse_arm_value(self) -> List[A.Stmt]:
        """The body of an arm of a MatchExpr, on the same line or as a block."""
        if self.cur.kind in (TokenKind.KW_RETURN, TokenKind.KW_BREAK, TokenKind.KW_CONTINUE):
            return [self.parse_stmt()]
        if self.cur.kind != TokenKind.NEWLINE:
            t = self.cur
            value = self._parse_expr_or_tuple()
            self.eat(TokenKind.NEWLINE)
            return [A.Yield(value, t.line, t.col)]
        self.eat(TokenKind.NEWLINE)
        body = self.parse_block()
        if body and isinstance(body[-1], A.ExprStmt):
            last = body[-1]
            body[-1] = A.Yield(last.expr, last.line, last.col)
        return body

    def parse_match(self, gives_value: bool = False) -> Union[A.ValueMatch, A.MatchStmt]:
        kw = self.eat(TokenKind.KW_MATCH)
        target = self.parse_expr()
        self.eat(TokenKind.COLON, "':' after match target")
        self.eat(TokenKind.NEWLINE)
        # The match body is a sequence of `case` arms inside one indented
        # block. We can't use parse_block here because parse_block calls
        # parse_stmt on each line and `case` is not a statement.
        self.eat(TokenKind.INDENT, "indented match body")
        m = self._parse_value_match(kw, target, gives_value)
        return self._as_match_stmt(m) or m

    @staticmethod
    def _as_match_stmt(m: A.ValueMatch) -> Optional[A.MatchStmt]:
        """`m` as a MatchStmt when every arm is a plain `Some(x)` / `None` or
        `Ok(x)` / `Err(e)`: that form requires both arms (specs 10 and 11).
        None for any other match."""
        found: dict[str, tuple[str, List[A.Stmt]]] = {}
        style = ""
        plain: List[tuple[A.MatchArm, A.CtorPattern]] = []
        for arm in m.arms:
            pat = arm.tuple_pats[0] if len(arm.tuple_pats) == 1 else None
            if not (isinstance(pat, A.CtorPattern) and isinstance(pat.ctor, str)
                    and all(isinstance(a, A.Name) for a in pat.args)):
                return None
            plain.append((arm, pat))
        for arm, pat in plain:
            assert isinstance(pat.ctor, str)
            this_style = "option" if pat.ctor in ("Some", "None") else "result"
            style = style or this_style
            if style != this_style:
                expected = "Some/None" if style == "option" else "Ok/Err"
                raise ParserError(f"mixed match arms: expected `{expected}` pair, got `{pat.ctor}`",
                                  pat.line, pat.col, len(pat.ctor))
            if pat.ctor in found:
                shown = "None" if pat.ctor == "None" else f"{pat.ctor}(...)"
                raise ParserError(f"duplicate `case {shown}` arm in match", pat.line, pat.col, len(pat.ctor))
            name = pat.args[0].name if pat.args else ""  # type: ignore[union-attr]
            found[pat.ctor] = (name, arm.body)
        if len(found) != 2:
            what = ("an Option must cover both Some and None" if style == "option"
                    else "a Result must cover both Ok and Err")
            raise ParserError(f"match on {what}", m.line, m.col, 5)
        if style == "option":
            return A.MatchStmt(m.target, style, *found["Some"], found["None"][1],
                               None, None, None, None, m.line, m.col)
        return A.MatchStmt(m.target, style, None, None, None, *found["Ok"], *found["Err"], m.line, m.col)

    def parse_select(self) -> A.SelectStmt:
        """`select:` with arms `case chan_recv(e) [as name]:`, `case chan_send(e, v):`,
        `case timeout(ms):`, and an optional final `case _:` (specs 78 and 103)."""
        kw = self.eat(TokenKind.IDENT)
        self.eat(TokenKind.COLON)
        self.eat(TokenKind.NEWLINE)
        self.eat(TokenKind.INDENT, "indented select body")
        arms: List[A.SelectArm] = []
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            case_tok = self.eat(TokenKind.KW_CASE, "`case` arm in select body")
            if arms and arms[-1].is_default:
                raise ParserError("`case _:` must be the last arm of a select",
                                  case_tok.line, case_tok.col, 4)
            t = self.cur
            chan: Optional[A.Expr] = None
            bind: Optional[str] = None
            value: Optional[A.Expr] = None
            timeout: Optional[A.Expr] = None
            if t.kind == TokenKind.IDENT and t.value == "_":
                self.i += 1
            elif t.kind == TokenKind.IDENT and t.value == "chan_recv" and self.peek(1).kind == TokenKind.LPAREN:
                self.i += 2
                chan = self.parse_expr()
                self.eat(TokenKind.RPAREN, "')' after the channel")
                if self.match(TokenKind.KW_AS):
                    bind = self.eat(TokenKind.IDENT, "name after 'as'").value
            elif t.kind == TokenKind.IDENT and t.value == "chan_send" and self.peek(1).kind == TokenKind.LPAREN:
                self.i += 2
                chan = self.parse_expr()
                self.eat(TokenKind.COMMA, "',' and the value to send")
                value = self.parse_expr()
                self.eat(TokenKind.RPAREN, "')' after the value")
            elif t.kind == TokenKind.IDENT and t.value == "timeout" and self.peek(1).kind == TokenKind.LPAREN:
                if any(a.timeout is not None for a in arms):
                    raise ParserError("a select has at most one `timeout` case", t.line, t.col, len(t.value))
                self.i += 2
                timeout = self.parse_expr()
                self.eat(TokenKind.RPAREN, "')' after the timeout")
            else:
                raise ParserError("a select case must be `chan_recv(ch) as name`, `chan_send(ch, v)`, "
                                  "`timeout(ms)` or `_`",
                                  t.line, t.col, max(1, len(t.value)))
            self.eat(TokenKind.COLON, "':' after select case")
            self.eat(TokenKind.NEWLINE)
            body = self.parse_block()
            arms.append(A.SelectArm(chan, bind, body, case_tok.line, case_tok.col, value, timeout))
        self.eat(TokenKind.DEDENT)
        if not any(a.chan is not None for a in arms):
            raise ParserError("a select needs at least one `chan_recv` or `chan_send` case", kw.line, kw.col, 6)
        if arms[-1].is_default and any(a.timeout is not None for a in arms):
            raise ParserError("a select with `case _:` never waits, so it cannot have a `timeout` case",
                              kw.line, kw.col, 6)
        return A.SelectStmt(arms, kw.line, kw.col)

    # Compound assignment operator token -> the binary operator (spec 27).
    _COMPOUND_OPS = {
        TokenKind.PLUS_ASSIGN: "+",
        TokenKind.MINUS_ASSIGN: "-",
        TokenKind.STAR_ASSIGN: "*",
        TokenKind.SLASH_ASSIGN: "/",
        TokenKind.PERCENT_ASSIGN: "%",
        TokenKind.AMP_ASSIGN: "&",
        TokenKind.PIPE_ASSIGN: "|",
        TokenKind.CARET_ASSIGN: "^",
        TokenKind.LSHIFT_ASSIGN: "<<",
        TokenKind.RSHIFT_ASSIGN: ">>",
    }

    def _parse_value_match(self, kw: Token, target: A.Expr, gives_value: bool) -> A.ValueMatch:
        """Arms with literal / `_` / binding patterns (spec 38); the match
        body's INDENT is already consumed."""
        arms: List[A.MatchArm] = []
        while self.cur.kind != TokenKind.DEDENT:
            if self.cur.kind == TokenKind.NEWLINE:
                self.i += 1
                continue
            arm = self._parse_case_pattern()
            self.eat(TokenKind.COLON, "':' after case pattern")
            if gives_value:
                arm.body = self._parse_arm_value()
            else:
                self.eat(TokenKind.NEWLINE)
                arm.body = self.parse_block()
            arms.append(arm)
        self.eat(TokenKind.DEDENT)
        return A.ValueMatch(target, arms, kw.line, kw.col, gives_value=gives_value)

    def _parse_case_pattern(self) -> A.MatchArm:
        """`case` and its pattern, as an arm without a body."""
        case_tok = self.eat(TokenKind.KW_CASE, "`case` arm in match body")
        patterns: List[A.Expr] = []
        bind: Optional[str] = None
        t = self.cur
        tuple_pats: List[Union[A.Expr, A.TuplePattern, A.CtorPattern]] = []
        if t.kind == TokenKind.IDENT and self.peek(1).kind != TokenKind.DOT:
            self.i += 1
            bind = None if t.value == "_" else t.value
        elif t.kind == TokenKind.LPAREN:
            tuple_pats.append(self._parse_tuple_pattern())
            while self.match(TokenKind.PIPE):
                tuple_pats.append(self._parse_tuple_pattern())
        else:
            patterns.append(self._parse_literal_pattern())
            while self.match(TokenKind.PIPE):
                patterns.append(self._parse_literal_pattern())
        if any(isinstance(p, A.CtorPattern) for p in patterns):
            tuple_pats, patterns = [*patterns], []
        return A.MatchArm(patterns, bind, [], case_tok.line, case_tok.col, tuple_pats)

    def _parse_tuple_pattern(self) -> A.TuplePattern:
        """`(p1, ..., pn)` with n >= 2 (spec 74)."""
        lp = self.eat(TokenKind.LPAREN)
        elems: List[Union[A.Expr, A.TuplePattern]] = []
        while True:
            t = self.cur
            if t.kind == TokenKind.LPAREN:
                elems.append(self._parse_tuple_pattern())
            elif t.kind == TokenKind.IDENT and self.peek(1).kind != TokenKind.DOT:
                self.i += 1
                elems.append(A.Name(t.value, t.line, t.col))
            else:
                elems.append(self._parse_literal_pattern())
            if not self._next_item(TokenKind.RPAREN):
                break
        self.eat(TokenKind.RPAREN, "')' after tuple pattern")
        if len(elems) < 2:
            raise ParserError("a tuple pattern needs at least two elements", lp.line, lp.col, 1)
        return A.TuplePattern(elems, lp.line, lp.col)

    def _parse_sub_patterns(self) -> List[Union[A.Expr, A.TuplePattern, A.CtorPattern]]:
        """`(p1, ..., pn)` after a constructor, with n >= 1 (spec 87)."""
        self.eat(TokenKind.LPAREN, "'(' in pattern")
        out: List[Union[A.Expr, A.TuplePattern, A.CtorPattern]] = []
        while True:
            t = self.cur
            if t.kind == TokenKind.LPAREN:
                out.append(self._parse_tuple_pattern())
            elif t.kind == TokenKind.IDENT and self.peek(1).kind != TokenKind.DOT:
                self.i += 1
                out.append(A.Name(t.value, t.line, t.col))
            else:
                out.append(self._parse_literal_pattern())
            if not self.match(TokenKind.COMMA) or self.cur.kind == TokenKind.RPAREN:
                break
        self.eat(TokenKind.RPAREN, "')' after pattern")
        return out

    def _parse_literal_pattern(self) -> Union[A.Expr, A.CtorPattern]:
        """A pattern that is not a name or a tuple: a literal, an enum
        variant, or a constructor pattern."""
        t = self.cur
        if t.kind == TokenKind.INT:
            self.i += 1
            return A.IntLit(int(t.value, 0), t.line, t.col)
        if t.kind == TokenKind.MINUS and self.peek(1).kind == TokenKind.INT:
            self.i += 2
            return A.IntLit(-int(self.toks[self.i - 1].value, 0), t.line, t.col)
        if t.kind == TokenKind.STRING:
            self.i += 1
            return A.StringLit(t.value, t.line, t.col)
        if t.kind in (TokenKind.KW_TRUE, TokenKind.KW_FALSE):
            self.i += 1
            return A.BoolLit(t.kind == TokenKind.KW_TRUE, t.line, t.col)
        if t.kind == TokenKind.IDENT and self.peek(1).kind == TokenKind.DOT:
            # An enum variant: `Enum.Variant` or `mod.Enum.Variant` (spec 77).
            self.i += 1
            pat: A.Expr = A.Name(t.value, t.line, t.col)
            while self.match(TokenKind.DOT):
                f = self.eat(TokenKind.IDENT, "variant name after '.'")
                pat = A.FieldAccess(pat, f.value, f.line, f.col)
            if self.cur.kind == TokenKind.LPAREN:
                assert isinstance(pat, A.FieldAccess)
                return A.CtorPattern(pat, self._parse_sub_patterns(), pat.line, pat.col)
            return pat
        if t.kind == TokenKind.KW_NONE:
            self.i += 1
            return A.CtorPattern("None", [], t.line, t.col)
        if t.kind in (TokenKind.KW_SOME, TokenKind.KW_OK, TokenKind.KW_ERR):
            self.i += 1
            args = self._parse_sub_patterns()
            if len(args) != 1:
                raise ParserError(f"`{t.value}(...)` takes one pattern, got {len(args)}",
                                  t.line, t.col, len(t.value))
            return A.CtorPattern(t.value, args, t.line, t.col)
        raise ParserError(
            "case pattern must be an int, string, or bool literal, an enum variant, "
            "`Some(...)` / `None` / `Ok(...)` / `Err(...)`, `_`, or a name",
            t.line, t.col, max(1, len(t.value)),
        )

    def parse_var_decl(self) -> A.VarDecl:
        name_tok = self.eat(TokenKind.IDENT)
        self.eat(TokenKind.COLON)
        ty = self.parse_type()
        self.eat(TokenKind.ASSIGN, "'=' in variable declaration")
        value = self._parse_value()
        return A.VarDecl(name_tok.value, ty, value, name_tok.line, name_tok.col)

    def parse_assign(self) -> A.Assign:
        name_tok = self.eat(TokenKind.IDENT)
        self.eat(TokenKind.ASSIGN)
        value = self._parse_value()
        return A.Assign(name_tok.value, value, name_tok.line, name_tok.col)

    @classmethod
    def _is_simple_key(cls, e: A.Expr) -> bool:
        """A literal or a plain path: safe to evaluate twice."""
        return isinstance(e, (A.IntLit, A.StringLit, A.BoolLit)) or cls._is_plain_path(e)

    @classmethod
    def _is_plain_path(cls, e: A.Expr) -> bool:
        """A name followed by field accesses and indexes with simple keys (no
        calls): evaluating it twice reads the same thing again."""
        while isinstance(e, (A.FieldAccess, A.Index)):
            if isinstance(e, A.Index) and not cls._is_simple_key(e.index):
                return False
            e = e.obj
        return isinstance(e, A.Name)

    def parse_expr_stmt(self) -> A.Stmt:
        t = self.cur
        expr = self.parse_expr()
        if self.cur.kind in self._COMPOUND_OPS and isinstance(expr, A.Index):
            # `d[k] OP= e` -> `d[k] = d[k] OP e` (spec 31). Both the object and
            # the key are evaluated twice, so they must be side-effect free.
            if not (self._is_plain_path(expr.obj) and self._is_simple_key(expr.index)):
                raise ParserError(
                    "invalid compound assignment target", t.line, t.col, max(1, len(t.value)),
                )
            op = self._COMPOUND_OPS[self.cur.kind]
            self.i += 1
            value = self.parse_expr()
            self.eat(TokenKind.NEWLINE)
            current = A.Index(expr.obj, expr.index, expr.line, expr.col)
            return A.IndexAssign(
                expr.obj, expr.index,
                A.BinOp(op, current, value, expr.line, expr.col),
                expr.line, expr.col,
            )
        if self.cur.kind in self._COMPOUND_OPS:
            # `a.b.f OP= e` -> `a.b.f = a.b.f OP e` (spec 27). The record path
            # is evaluated twice, so it may only be names and field accesses.
            if not isinstance(expr, A.FieldAccess) or not self._is_plain_path(expr.obj):
                raise ParserError(
                    "invalid compound assignment target", t.line, t.col, max(1, len(t.value)),
                )
            op = self._COMPOUND_OPS[self.cur.kind]
            self.i += 1
            value = self.parse_expr()
            self.eat(TokenKind.NEWLINE)
            current = A.FieldAccess(expr.obj, expr.field, expr.line, expr.col)
            return A.FieldAssign(
                expr.obj, expr.field,
                A.BinOp(op, current, value, expr.line, expr.col),
                expr.line, expr.col,
            )
        if self.cur.kind == TokenKind.ASSIGN:
            if isinstance(expr, A.Index):
                # `obj[k] = v`: sema accepts it for dicts only (spec 31).
                self.i += 1  # consume '='
                value = self._parse_value()
                return A.IndexAssign(expr.obj, expr.index, value, expr.line, expr.col)
            if isinstance(expr, A.Slice):
                raise ParserError(
                    "cannot assign to a slice", t.line, t.col, max(1, len(t.value)),
                )
            # `obj.field = value` (spec 20): the only assignable expression.
            if not isinstance(expr, A.FieldAccess):
                raise ParserError(
                    "invalid assignment target", t.line, t.col, max(1, len(t.value)),
                )
            self.i += 1  # consume '='
            value = self._parse_value()
            return A.FieldAssign(expr.obj, expr.field, value, expr.line, expr.col)
        self.eat(TokenKind.NEWLINE)
        return A.ExprStmt(expr, t.line, t.col)

    # ------- expressions -------
    def parse_expr(self) -> A.Expr:
        if self.cur.kind == TokenKind.KW_LAMBDA:
            return self.parse_lambda()
        return self.parse_ternary()

    def parse_lambda(self) -> A.Expr:
        # `lambda [a, b]: expr` (spec 71). The body is one expression; it may
        # itself be a lambda or a ternary.
        t = self.eat(TokenKind.KW_LAMBDA)
        params: List[str] = []
        if self.cur.kind != TokenKind.COLON:
            params.append(self.eat(TokenKind.IDENT, "lambda parameter name").value)
            while self.match(TokenKind.COMMA):
                params.append(self.eat(TokenKind.IDENT, "lambda parameter name").value)
        self.eat(TokenKind.COLON, "':' after lambda parameters")
        body = self.parse_expr()
        return A.Lambda(params, body, t.line, t.col)

    def parse_ternary(self) -> A.Expr:
        # Conditional expression: `then if cond else els` (Python ternary).
        # Lowest precedence; the `else` branch parses another ternary so that
        # chained `a if p else b if q else c` is right-associative.
        then = self.parse_or()
        if self.cur.kind != TokenKind.KW_IF:
            return then
        t = self.cur
        self.i += 1  # consume `if`
        cond = self.parse_or()
        self.eat(TokenKind.KW_ELSE, "'else' in conditional expression")
        els = self.parse_ternary()
        return A.IfExpr(then, cond, els, t.line, t.col)

    def parse_or(self) -> A.Expr:
        left = self.parse_and()
        while self.cur.kind == TokenKind.KW_OR:
            t = self.cur
            self.i += 1
            right = self.parse_and()
            left = A.BinOp("or", left, right, t.line, t.col)
        return left

    def parse_and(self) -> A.Expr:
        left = self.parse_not()
        while self.cur.kind == TokenKind.KW_AND:
            t = self.cur
            self.i += 1
            right = self.parse_not()
            left = A.BinOp("and", left, right, t.line, t.col)
        return left

    def parse_not(self) -> A.Expr:
        if self.cur.kind == TokenKind.KW_NOT:
            t = self.cur
            self.i += 1
            inner = self.parse_not()
            return A.UnaryOp("not", inner, t.line, t.col)
        return self.parse_cmp()

    def parse_cmp(self) -> A.Expr:
        left = self.parse_bitor()
        if self.cur.kind in _CMP_TOKENS:
            t = self.cur
            op = _CMP_TOKENS[t.kind]
            self.i += 1
            right = self.parse_bitor()
            left = A.BinOp(op, left, right, t.line, t.col)
        elif self.cur.kind == TokenKind.KW_IN:
            t = self.eat(TokenKind.KW_IN)
            left = A.BinOp("in", left, self.parse_bitor(), t.line, t.col)
        elif self.cur.kind == TokenKind.KW_NOT and self.peek(1).kind == TokenKind.KW_IN:
            t = self.eat(TokenKind.KW_NOT)
            self.eat(TokenKind.KW_IN)
            left = A.BinOp("not in", left, self.parse_bitor(), t.line, t.col)
        else:
            return left
        t = self.cur
        if t.kind in _CMP_TOKENS or t.kind == TokenKind.KW_IN or (
                t.kind == TokenKind.KW_NOT and self.peek(1).kind == TokenKind.KW_IN):
            raise ParserError("comparisons cannot be chained; write `a < b and b < c`",
                              t.line, t.col, len(t.value or ""))
        return left

    def parse_bitor(self) -> A.Expr:
        left = self.parse_bitxor()
        while self.cur.kind in _BITOR_TOKENS:
            t = self.cur
            op = _BITOR_TOKENS[t.kind]
            self.i += 1
            right = self.parse_bitxor()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_bitxor(self) -> A.Expr:
        left = self.parse_bitand()
        while self.cur.kind in _BITXOR_TOKENS:
            t = self.cur
            op = _BITXOR_TOKENS[t.kind]
            self.i += 1
            right = self.parse_bitand()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_bitand(self) -> A.Expr:
        left = self.parse_shift()
        while self.cur.kind in _BITAND_TOKENS:
            t = self.cur
            op = _BITAND_TOKENS[t.kind]
            self.i += 1
            right = self.parse_shift()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_shift(self) -> A.Expr:
        left = self.parse_add()
        while self.cur.kind in _SHIFT_TOKENS:
            t = self.cur
            op = _SHIFT_TOKENS[t.kind]
            self.i += 1
            right = self.parse_add()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_add(self) -> A.Expr:
        left = self.parse_mul()
        while self.cur.kind in _ADD_TOKENS:
            t = self.cur
            op = _ADD_TOKENS[t.kind]
            self.i += 1
            right = self.parse_mul()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_mul(self) -> A.Expr:
        left = self.parse_unary()
        while self.cur.kind in _MUL_TOKENS:
            t = self.cur
            op = _MUL_TOKENS[t.kind]
            self.i += 1
            if t.kind == TokenKind.STAR and self.cur.kind == TokenKind.STAR and self.cur.col == t.col + 1:
                raise ParserError("there is no `**` operator; use `x * x`, or `pow(x, y)` for floats",
                                  t.line, t.col, 2)
            right = self.parse_unary()
            left = A.BinOp(op, left, right, t.line, t.col)
        return left

    def parse_unary(self) -> A.Expr:
        t = self.cur
        if t.kind == TokenKind.MINUS:
            self.i += 1
            inner = self.parse_unary()
            return A.UnaryOp("-", inner, t.line, t.col)
        if t.kind == TokenKind.TILDE:
            self.i += 1
            inner = self.parse_unary()
            return A.UnaryOp("~", inner, t.line, t.col)
        if t.kind == TokenKind.KW_AWAIT:
            self.i += 1
            inner = self.parse_unary()
            return A.AwaitExpr(inner, t.line, t.col)
        if t.kind == TokenKind.KW_SPAWN:
            self.i += 1
            # spawn must be followed by a call expression
            atom = self.parse_atom_postfix()
            if not isinstance(atom, (A.Call, A.CallValue)):
                raise ParserError(
                    "'spawn' must be followed by a function call",
                    t.line,
                    t.col,
                    5,
                )
            return A.SpawnExpr(atom, t.line, t.col)
        if t.kind == TokenKind.KW_SOME:
            self.i += 1
            self.eat(TokenKind.LPAREN, "'(' after Some")
            arg = self.parse_expr()
            self.eat(TokenKind.RPAREN, "')' to close Some(...)")
            return A.SomeExpr(arg, t.line, t.col)
        if t.kind == TokenKind.KW_NONE:
            self.i += 1
            return A.NoneExpr(t.line, t.col)
        if t.kind == TokenKind.KW_OK:
            self.i += 1
            self.eat(TokenKind.LPAREN, "'(' after Ok")
            arg = self.parse_expr()
            self.eat(TokenKind.RPAREN, "')' to close Ok(...)")
            return A.OkExpr(arg, t.line, t.col)
        if t.kind == TokenKind.KW_ERR:
            self.i += 1
            self.eat(TokenKind.LPAREN, "'(' after Err")
            arg = self.parse_expr()
            self.eat(TokenKind.RPAREN, "')' to close Err(...)")
            return A.ErrExpr(arg, t.line, t.col)
        return self.parse_atom_postfix()

    def parse_atom_postfix(self) -> A.Expr:
        atom = self.parse_atom()
        # Only allow call when atom is a bare Name (MVP: no first-class fns).
        if self.cur.kind == TokenKind.LPAREN and isinstance(atom, A.Name):
            self.i += 1  # consume '('
            args = self._parse_arglist()
            atom = A.Call(atom.name, args, atom.line, atom.col)
        while self.cur.kind in (TokenKind.DOT, TokenKind.LPAREN, TokenKind.LBRACK,
                                TokenKind.QUESTION):
            if self.cur.kind == TokenKind.QUESTION:
                # `expr?` propagates None / Err to the caller (spec 79).
                q = self.cur
                self.i += 1
                atom = A.TryExpr(atom, q.line, q.col)
                continue
            if self.cur.kind == TokenKind.LBRACK:
                atom = self._parse_subscript(atom)
                continue
            if self.cur.kind == TokenKind.LPAREN:
                # Call of a function value: `a.b.f(x)`, `pick()(x)` (spec 21).
                self.i += 1  # consume '('
                args = self._parse_arglist()
                atom = A.CallValue(atom, args, atom.line, atom.col)
                continue
            self.i += 1  # consume '.'
            name = self.eat(TokenKind.IDENT, "name after '.'")
            if isinstance(atom, A.Name) and self.cur.kind == TokenKind.LPAREN:
                # `q.f(...)`: a module-qualified call (spec 17), or a call of
                # a function-valued field when `q` is a local (spec 21; sema
                # decides).
                self.i += 1  # consume '('
                args = self._parse_arglist()
                atom = A.Call(name.value, args, atom.line, atom.col, module=atom.name)
            else:
                # Field access `expr.field` (spec 20).
                atom = A.FieldAccess(atom, name.value, name.line, name.col)
        return atom

    def _lower_fstring(self, t: Token) -> A.Expr:
        """f"a{x}b" -> "a" + str(x) + "b" (spec 34); `{x:spec}` becomes a
        FormatExpr in place of the str() call (spec 92)."""
        pieces: List[A.Expr] = []
        for kind, text, line, col in t.parts or []:
            if kind == "lit":
                pieces.append(A.StringLit(text, line, col))
                continue
            if kind == "spec":
                shown = pieces.pop()
                assert isinstance(shown, A.Call)
                pieces.append(A.FormatExpr(shown.args[0], _parse_format_spec(text, line, col), line, col))
                continue
            col += len(text) - len(text.lstrip())
            toks = placeholder_tokens(text.strip(), line, col)
            sub = Parser(toks)
            expr = sub.parse_expr()
            if sub.cur.kind not in (TokenKind.NEWLINE, TokenKind.EOF):
                raise ParserError(
                    "invalid expression in f-string",
                    sub.cur.line, sub.cur.col, max(1, len(sub.cur.value)),
                )
            pieces.append(A.Call("str", [expr], line, col))
        if not pieces:
            return A.StringLit("", t.line, t.col)
        out = pieces[0]
        if not isinstance(out, A.StringLit):
            out = A.BinOp("+", A.StringLit("", t.line, t.col), out, t.line, t.col)
        for p in pieces[1:]:
            out = A.BinOp("+", out, p, t.line, t.col)
        return out

    def _parse_subscript(self, obj: A.Expr) -> A.Expr:
        """`[index]` or `[start?:stop?]` after `obj` (spec 29)."""
        lb = self.eat(TokenKind.LBRACK)
        start: Optional[A.Expr] = None
        if self.cur.kind != TokenKind.COLON:
            start = self.parse_expr()
        if self.match(TokenKind.COLON):
            stop: Optional[A.Expr] = None
            if self.cur.kind != TokenKind.RBRACK:
                stop = self.parse_expr()
            self.eat(TokenKind.RBRACK, "']' to close the slice")
            return A.Slice(obj, start, stop, lb.line, lb.col)
        self.eat(TokenKind.RBRACK, "']' to close the index")
        assert start is not None
        return A.Index(obj, start, lb.line, lb.col)

    def _parse_arglist(self) -> List[A.Expr]:
        """Parse a comma-separated argument list, with `(` already consumed,
        up to and including the closing `)`."""
        args: List[A.Expr] = []
        seen_keyword = False
        if self.cur.kind != TokenKind.RPAREN:
            while True:
                if self.cur.kind == TokenKind.IDENT and self.peek(1).kind == TokenKind.ASSIGN:
                    # Keyword argument `name=value` (spec 41).
                    name = self.eat(TokenKind.IDENT)
                    self.i += 1  # '='
                    args.append(A.KeywordArg(name.value, self.parse_expr(), name.line, name.col))
                    seen_keyword = True
                elif self.cur.kind == TokenKind.STAR:
                    star = self.eat(TokenKind.STAR)
                    args.append(A.StarArg(self.parse_expr(), star.line, star.col))
                else:
                    if seen_keyword:
                        raise ParserError("positional argument after keyword argument",
                                          self.cur.line, self.cur.col, max(1, len(self.cur.value)))
                    args.append(self.parse_expr())
                if not self._next_item(TokenKind.RPAREN):
                    break
        self.eat(TokenKind.RPAREN, "')'")
        return args

    def parse_atom(self) -> A.Expr:
        t = self.cur
        if t.kind == TokenKind.INT:
            self.i += 1
            # base=0 auto-detects 0x/0o/0b prefixes; underscores are accepted
            # by Python's int(). Plain decimals (incl. "0") work too because
            # the lexer never emits a leading-zero non-zero decimal.
            return A.IntLit(int(t.value, 0), t.line, t.col)
        if t.kind == TokenKind.FLOAT:
            self.i += 1
            return A.FloatLit(float(t.value), t.line, t.col)
        if t.kind == TokenKind.STRING:
            self.i += 1
            return A.StringLit(t.value, t.line, t.col)
        if t.kind == TokenKind.BYTES:
            self.i += 1
            return A.BytesLit(t.value.encode("latin-1"), t.line, t.col)
        if t.kind == TokenKind.FSTRING:
            self.i += 1
            return self._lower_fstring(t)
        if t.kind == TokenKind.KW_TRUE:
            self.i += 1
            return A.BoolLit(True, t.line, t.col)
        if t.kind == TokenKind.KW_FALSE:
            self.i += 1
            return A.BoolLit(False, t.line, t.col)
        if t.kind == TokenKind.IDENT:
            self.i += 1
            return A.Name(t.value, t.line, t.col)
        # `int(x)` / `float(x)` conversions (spec 26): the type keywords act
        # as builtin function names when called.
        if t.kind in (TokenKind.KW_INT, TokenKind.KW_FLOAT) and self.peek(1).kind == TokenKind.LPAREN:
            self.i += 1
            return A.Name(t.value, t.line, t.col)
        if t.kind == TokenKind.LBRACE:
            # Dict literal `{k: v, ...}` (spec 36).
            self.i += 1
            keys: List[A.Expr] = []
            values: List[A.Expr] = []
            if self.cur.kind != TokenKind.RBRACE:
                while True:
                    keys.append(self.parse_expr())
                    self.eat(TokenKind.COLON, "':' between a dict key and its value")
                    values.append(self.parse_expr())
                    if self.cur.kind == TokenKind.KW_FOR:
                        raise ParserError("there are no dict comprehensions; fill the dict in a loop",
                                          self.cur.line, self.cur.col, 3)
                    if not self._next_item(TokenKind.RBRACE):
                        break
            self.eat(TokenKind.RBRACE, "'}' to close the dict")
            return A.DictLit(keys, values, t.line, t.col)
        if t.kind == TokenKind.LBRACK:
            # List literal `[e1, ..., en]` (spec 29).
            self.i += 1
            elems: List[A.Expr] = []
            if self.cur.kind != TokenKind.RBRACK:
                elems.append(self.parse_expr())
                if self.cur.kind == TokenKind.KW_FOR:
                    return self._parse_comprehension(elems[0], t)
                while self._next_item(TokenKind.RBRACK):
                    elems.append(self.parse_expr())
            self.eat(TokenKind.RBRACK, "']' to close the list")
            return A.ListLit(elems, t.line, t.col)
        if t.kind == TokenKind.LPAREN:
            self.i += 1
            inner = self.parse_expr()
            if self.cur.kind == TokenKind.COMMA:
                # Tuple literal `(e1, ..., en)` (spec 37).
                elems = [inner]
                while self._next_item(TokenKind.RPAREN):
                    elems.append(self.parse_expr())
                self.eat(TokenKind.RPAREN, "')' to close the tuple")
                if len(elems) < 2:
                    raise ParserError("a tuple needs at least two elements", t.line, t.col, 1)
                return A.TupleLit(elems, t.line, t.col)
            self.eat(TokenKind.RPAREN, "')'")
            return inner
        raise ParserError(
            f"unexpected token in expression: {t.kind.name}",
            t.line, t.col,
            max(1, len(t.value)),
        )


def parse(tokens: List[Token]) -> A.Module:
    p = Parser(tokens)
    with deep_recursion(lambda: ParserError(TOO_DEEP, p.cur.line, p.cur.col)):
        return p.parse_module()
