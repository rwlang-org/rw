"""`rwc fmt` (spec 104): rewrite the layout of a source file.

Works on tokens and comments, not on the AST: the AST has no comments, no
parentheses, and no spelling of literals. Only whitespace between tokens
changes, and the result is lexed again to make sure of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .lexer import Lexer, Token, TokenKind as K
from .parser import parse

INDENT = "    "

_OPEN = {K.LPAREN, K.LBRACK, K.LBRACE}
_CLOSE = {K.RPAREN, K.RBRACK, K.RBRACE}
# Tokens that can end a value or a type: `-` after one is binary, `(` a call,
# and `[` an index or a type argument.
_VALUE_END = _CLOSE | {
    K.IDENT, K.INT, K.FLOAT, K.STRING, K.BYTES, K.FSTRING, K.QUESTION,
    K.KW_TRUE, K.KW_FALSE, K.KW_VOID, K.KW_INT, K.KW_FLOAT, K.KW_BOOL, K.KW_STRING, K.KW_BYTES,
    K.KW_LIST, K.KW_OPTION, K.KW_RESULT, K.KW_FUTURE, K.KW_SOME, K.KW_NONE, K.KW_OK, K.KW_ERR,
}
_BLOCK_DEFS = {K.KW_DEF, K.KW_CLASS, K.KW_ENUM}


class FormatError(Exception):
    """The result would not mean the same; a bug in this module."""


@dataclass
class _Bracket:
    kind: K
    indent: int          # of the output line that holds the opening bracket
    lambdas: int = 0     # `lambda`s directly inside that still wait for their `:`


@dataclass
class _Comment:
    start: int
    text: str
    own_line: bool


@dataclass
class _Out:
    lines: List[str] = field(default_factory=list)

    def blank(self) -> None:
        if self.lines and self.lines[-1]:
            self.lines.append("")


class _Formatter:
    def __init__(self, source: str) -> None:
        self.lexer = Lexer(source)
        self.tokens = self.lexer.lex()
        self.src = self.lexer.source
        self.comments = [self._comment(s, e) for s, e in self.lexer.comments]
        self.out = _Out()

    def _comment(self, start: int, end: int) -> _Comment:
        before = self.src[self.src.rfind("\n", 0, start) + 1:start]
        return _Comment(start, self.src[start:end].rstrip(), not before.strip())

    def _column(self, pos: int) -> int:
        return pos - (self.src.rfind("\n", 0, pos) + 1)

    def _blank_before(self, pos: int) -> bool:
        """Whether the line above the one at `pos` is empty."""
        line = self.src.rfind("\n", 0, pos)
        return line > 0 and not self.src[self.src.rfind("\n", 0, line) + 1:line].strip()

    # ---------- statements ----------
    def run(self) -> str:
        columns = [0]        # source columns of the open blocks
        after_block = False  # the previous statement ended a top-level block
        opened = False       # the previous line opened a block
        line: List[Token] = []
        for tok in self.tokens:
            if tok.kind == K.INDENT or tok.kind == K.DEDENT:
                continue     # columns are taken from the statements themselves
            if tok.kind not in (K.NEWLINE, K.EOF):
                line.append(tok)
                continue
            pos = line[0].start if line else len(self.src)
            column = self._column(pos) if line else 0
            old = list(columns)
            while columns[-1] > column:
                columns.pop()
            if column > columns[-1]:
                columns.append(column)
            level = len(columns) - 1
            after_block = after_block or (level == 0 and len(old) > 1)
            is_def = bool(line) and level == 0 and line[-1].kind == K.COLON and _definition(line).kind in _BLOCK_DEFS

            want_blank = bool(line) and level == 0 and (is_def or after_block)
            leading = self._take_comments(pos)
            for c in leading:
                depth = self._comment_level(self._column(c.start), old, level)
                if self._blank_before(c.start) and not opened:
                    self.out.blank()
                elif want_blank and depth == 0 and self._attached(c, leading, pos):
                    self.out.blank()
                if depth == 0 and self._attached(c, leading, pos):
                    want_blank = False
                self.out.lines.append(INDENT * depth + c.text)
                opened = False
            if not line:
                break
            if want_blank or (self._blank_before(pos) and not opened):
                self.out.blank()
            self._statement(line, level)
            opened = line[-1].kind == K.COLON
            after_block = False
            line = []
        while self.out.lines and not self.out.lines[-1]:
            self.out.lines.pop()
        return "".join(ln + "\n" for ln in self.out.lines)

    def _take_comments(self, pos: int) -> List[_Comment]:
        n = 0
        while n < len(self.comments) and self.comments[n].start < pos:
            n += 1
        taken, self.comments = self.comments[:n], self.comments[n:]
        return taken

    def _attached(self, c: _Comment, leading: List[_Comment], pos: int) -> bool:
        """Whether only comment lines are between `c` and the statement at `pos`."""
        rest = [x.start for x in leading if x.start > c.start] + [pos]
        return not any(self._blank_before(p) for p in rest)

    @staticmethod
    def _comment_level(column: int, old: List[int], level: int) -> int:
        """A comment goes with the statement below it, unless it is indented
        like a block that ends here."""
        depth = level
        for d in range(level + 1, len(old)):
            if column >= old[d]:
                depth = d
        return depth

    # ---------- one statement ----------
    def _statement(self, toks: List[Token], level: int) -> None:
        text = INDENT * level
        indent = level       # of the current output line
        shift = len(text) - self._column(toks[0].start)
        stack: List[_Bracket] = []
        prev: Optional[Token] = None
        before_prev: Optional[Token] = None
        for tok in toks:
            if prev is not None:
                broken = False
                for c in self._take_comments(tok.start):
                    inner = stack[-1].indent + 1 if stack else indent
                    if c.own_line:
                        if not broken:
                            self.out.lines.append(text)
                        if self._blank_before(c.start):
                            self.out.blank()
                        self.out.lines.append(INDENT * inner + c.text)
                    else:
                        self.out.lines.append(self._with_comment(text, c, shift))
                    broken = True
                if broken or "\n" in self.src[prev.end:tok.start]:
                    if not broken:
                        self.out.lines.append(text)
                    closing = tok.kind in _CLOSE
                    indent = stack[-1].indent + (0 if closing else 1)
                    if self._blank_before(tok.start) and not closing and prev.kind not in _OPEN:
                        self.out.blank()
                    text = INDENT * indent
                    shift = len(text) - self._column(tok.start)
                elif self._space(before_prev, prev, tok, stack, _definition(toks)):
                    text += " "
            if prev is not None and prev.kind == K.COLON and stack and stack[-1].lambdas:
                stack[-1].lambdas -= 1
            if tok.kind in _CLOSE and stack:
                stack.pop()
            elif tok.kind in _OPEN:
                stack.append(_Bracket(tok.kind, indent))
            elif tok.kind == K.KW_LAMBDA and stack:
                stack[-1].lambdas += 1
            text += self.src[tok.start:tok.end]
            before_prev, prev = prev, tok
        assert prev is not None
        eol = self.src.find("\n", prev.end)
        for c in self._take_comments(eol):
            text = self._with_comment(text, c, shift)
        self.out.lines.append(text)

    def _with_comment(self, text: str, c: _Comment, shift: int) -> str:
        """Two spaces before a trailing comment, or more if it was further to
        the right, so that aligned comments stay aligned."""
        last = text[text.rfind("\n") + 1:]
        return text + " " * max(2, self._column(c.start) + shift - len(last)) + c.text

    @staticmethod
    def _space(before: Optional[Token], prev: Token, tok: Token, stack: List[_Bracket], first: Token) -> bool:
        """Whether a space goes between two tokens on one line."""
        p, t = prev.kind, tok.kind
        if t in _CLOSE or t in (K.COMMA, K.COLON, K.DOT, K.QUESTION) or p in _OPEN or p == K.DOT:
            return False
        if _is_unary(before, prev):
            return False
        if stack:
            top = stack[-1]
            # `def f[T: Trait]`, and the same for a class or an enum.
            type_params = first.kind in (K.KW_DEF, K.KW_CLASS, K.KW_ENUM) and len(stack) == 1
            if p == K.COLON and top.kind == K.LBRACK and not top.lambdas and not type_params:
                return False     # a slice
            if K.ASSIGN in (p, t) and not (first.kind in (K.KW_DEF, K.KW_EXTERN) and len(stack) == 1):
                return False     # a keyword argument
        return not (t in (K.LPAREN, K.LBRACK) and p in _VALUE_END)


def _definition(line: List[Token]) -> Token:
    """The first token of a statement, after a `pub`."""
    is_pub = line[0].kind == K.IDENT and line[0].value == "pub" and len(line) > 1
    return line[1] if is_pub else line[0]


def _is_unary(before: Optional[Token], op: Token) -> bool:
    return op.kind == K.TILDE or (op.kind in (K.MINUS, K.STAR) and (before is None or before.kind not in _VALUE_END))


def _meaning(tokens: List[Token]) -> List[Tuple[K, str, object]]:
    """What the parser sees, without positions."""
    return [(t.kind, t.value, [p[:2] for p in t.parts] if t.parts else None) for t in tokens]


def format_source(source: str) -> str:
    """The formatted source. Raises LexerError or ParserError if it does not parse."""
    fmt = _Formatter(source)
    parse(fmt.tokens)
    comments = [c.text for c in fmt.comments]
    result = fmt.run()
    again = Lexer(result)
    if _meaning(again.lex()) != _meaning(fmt.tokens) or comments != [
            again.source[s:e].rstrip() for s, e in again.comments]:
        raise FormatError("formatting would change the program; please report this as a bug")
    return result
