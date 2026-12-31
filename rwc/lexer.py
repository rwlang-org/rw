"""rw lexer: produces a token stream with INDENT/DEDENT/NEWLINE tokens.

The lexer is line-oriented. For each non-blank, non-comment-only line:
  1. Compute its indentation depth and emit INDENT/DEDENT tokens relative
     to the previous indent stack.
  2. Tokenize the line content.
  3. Emit a NEWLINE token at the end.

Blank lines and pure-comment lines are skipped for indentation purposes.
At end-of-file, any remaining indents are closed with DEDENT tokens, and
a final NEWLINE + EOF are emitted.

Errors are raised as LexerError carrying file/line/col for diagnostics.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from enum import Enum, auto


class TokenKind(Enum):
    # Structural
    NEWLINE = auto()
    INDENT = auto()
    DEDENT = auto()
    EOF = auto()

    # Literals
    INT = auto()
    FLOAT = auto()
    STRING = auto()
    BYTES = auto()  # b"..." (spec 94); value holds one character per byte
    FSTRING = auto()  # f"..." (spec 34); see Token.parts

    # Identifier + keyword
    IDENT = auto()
    KW_DEF = auto()
    KW_RETURN = auto()
    KW_IF = auto()
    KW_ELIF = auto()
    KW_ELSE = auto()
    KW_WHILE = auto()
    KW_BREAK = auto()
    KW_CONTINUE = auto()
    KW_ASSERT = auto()
    KW_WITH = auto()    # spec 47
    KW_DEFER = auto()   # spec 47
    KW_LAMBDA = auto()  # spec 71
    KW_AND = auto()
    KW_OR = auto()
    KW_NOT = auto()
    KW_TRUE = auto()
    KW_FALSE = auto()
    KW_VOID = auto()
    KW_SPAWN = auto()
    KW_AWAIT = auto()
    KW_FUTURE = auto()
    # Type names (treated as keywords for clarity)
    KW_INT = auto()
    KW_FLOAT = auto()
    KW_BOOL = auto()
    KW_STRING = auto()
    KW_BYTES = auto()
    KW_LIST = auto()
    KW_OPTION = auto()
    KW_MATCH = auto()
    KW_CASE = auto()
    KW_SOME = auto()
    KW_NONE = auto()
    KW_RESULT = auto()
    KW_OK = auto()
    KW_ERR = auto()
    # Reserved for the future (cause errors in Sema, but tokenizable)
    KW_EXTERN = auto()
    KW_CLASS = auto()
    KW_IMPORT = auto()
    KW_FOR = auto()
    KW_IN = auto()
    KW_AS = auto()
    KW_FROM = auto()
    KW_TYPE = auto()
    KW_ENUM = auto()

    # Punctuation / operators
    LPAREN = auto()
    RPAREN = auto()
    LBRACE = auto()  # { (dict literals, spec 36)
    RBRACE = auto()  # }
    LBRACK = auto()
    RBRACK = auto()
    COMMA = auto()
    COLON = auto()
    DOT = auto()  # . (qualified call: module.func)
    ARROW = auto()  # ->
    ASSIGN = auto()  # =
    # Compound assignment (spec 27).
    PLUS_ASSIGN = auto()     # +=
    MINUS_ASSIGN = auto()    # -=
    STAR_ASSIGN = auto()     # *=
    SLASH_ASSIGN = auto()    # /=
    PERCENT_ASSIGN = auto()  # %=
    AMP_ASSIGN = auto()      # &=
    PIPE_ASSIGN = auto()     # |=
    CARET_ASSIGN = auto()    # ^=
    LSHIFT_ASSIGN = auto()   # <<=
    RSHIFT_ASSIGN = auto()   # >>=
    PLUS = auto()
    MINUS = auto()
    STAR = auto()
    SLASH = auto()
    PERCENT = auto()
    EQ = auto()  # ==
    NE = auto()  # !=
    LT = auto()
    LE = auto()
    GT = auto()
    GE = auto()
    AMP = auto()  # &
    PIPE = auto()  # |
    CARET = auto()  # ^
    TILDE = auto()  # ~
    QUESTION = auto()  # ? (error propagation, spec 79)
    LSHIFT = auto()  # <<
    RSHIFT = auto()  # >>


KEYWORDS: dict[str, TokenKind] = {
    "def": TokenKind.KW_DEF,
    "return": TokenKind.KW_RETURN,
    "if": TokenKind.KW_IF,
    "elif": TokenKind.KW_ELIF,
    "else": TokenKind.KW_ELSE,
    "while": TokenKind.KW_WHILE,
    "break": TokenKind.KW_BREAK,
    "continue": TokenKind.KW_CONTINUE,
    "assert": TokenKind.KW_ASSERT,
    "with": TokenKind.KW_WITH,
    "defer": TokenKind.KW_DEFER,
    "lambda": TokenKind.KW_LAMBDA,
    "and": TokenKind.KW_AND,
    "or": TokenKind.KW_OR,
    "not": TokenKind.KW_NOT,
    "true": TokenKind.KW_TRUE,
    "false": TokenKind.KW_FALSE,
    "void": TokenKind.KW_VOID,
    "spawn": TokenKind.KW_SPAWN,
    "await": TokenKind.KW_AWAIT,
    "Future": TokenKind.KW_FUTURE,
    "int": TokenKind.KW_INT,
    "float": TokenKind.KW_FLOAT,
    "bool": TokenKind.KW_BOOL,
    "string": TokenKind.KW_STRING,
    "Bytes": TokenKind.KW_BYTES,
    "List": TokenKind.KW_LIST,
    "Option": TokenKind.KW_OPTION,
    "match": TokenKind.KW_MATCH,
    "case": TokenKind.KW_CASE,
    "Some": TokenKind.KW_SOME,
    "None": TokenKind.KW_NONE,
    "Result": TokenKind.KW_RESULT,
    "Ok": TokenKind.KW_OK,
    "Err": TokenKind.KW_ERR,
    "extern": TokenKind.KW_EXTERN,
    "class": TokenKind.KW_CLASS,
    "import": TokenKind.KW_IMPORT,
    "for": TokenKind.KW_FOR,
    "in": TokenKind.KW_IN,
    "as": TokenKind.KW_AS,
    "from": TokenKind.KW_FROM,
    "type": TokenKind.KW_TYPE,
    "enum": TokenKind.KW_ENUM,
}


@dataclass
class Token:
    kind: TokenKind
    value: str
    line: int  # 1-origin
    col: int  # 1-origin
    # FSTRING only (spec 34): ("lit", text, line, col) with escapes already
    # processed, or ("expr", source, line, col) for a `{...}` part, followed
    # by ("spec", text, line, col) when it has a format spec (spec 92).
    parts: Optional[List[Tuple[str, str, int, int]]] = None
    # Where the token is in the source, as offsets; -1 for tokens without text
    # (NEWLINE, INDENT, DEDENT, EOF). For the formatter (spec 104).
    start: int = field(default=-1, compare=False)
    end: int = field(default=-1, compare=False)

    def __repr__(self) -> str:
        return f"Token({self.kind.name}, {self.value!r}, {self.line}:{self.col})"


_HEX_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")
_UNICODE_ESCAPE = re.compile(r"\\u\{([0-9a-fA-F]{1,6})\}")


def _dedent(items: List[Tuple[str, str, int, int]]) -> List[Tuple[str, str, int, int]]:
    """The items of a triple-quoted literal without the indentation of the source
    (spec 93). When the text starts on the line after the opening quotes, that
    line break goes, and so does the indentation common to all lines that are
    not blank and to the closing quotes. Only blanks written as such count, not
    escapes."""
    def is_src(item: Tuple[str, str, int, int], chars: str) -> bool:
        return item[0] == "src" and item[1] in chars

    if not items or not is_src(items[0], "\n"):
        return items
    lines: List[List[Tuple[str, str, int, int]]] = [[]]
    for item in items[1:]:
        lines[-1].append(item)
        if is_src(item, "\n"):
            lines.append([])
    margin: Optional[str] = None
    for n, ln in enumerate(lines):
        k = 0
        while k < len(ln) and is_src(ln[k], " \t"):
            k += 1
        blank = k == len(ln) or is_src(ln[k], "\n")
        if blank and n < len(lines) - 1:
            lines[n] = ln[k:]
            continue
        indent = "".join(text for _, text, _, _ in ln[:k])
        margin = indent if margin is None else os.path.commonprefix([margin, indent])
        if blank:
            lines[n] = ln[:0]   # only the closing quotes
    width = len(margin or "")
    return [item for ln in lines
            for item in (ln[width:] if ln and not is_src(ln[0], "\n") else ln)]


class LexerError(Exception):
    def __init__(self, message: str, line: int, col: int, length: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.length = length


# Not str.isdigit(), which is also true for characters such as "³" and "٣".
_DIGITS = frozenset("0123456789")


class Lexer:
    def __init__(self, source: str, filename: str = "<input>", first_line: int = 1) -> None:
        # Normalize line endings; keep trailing newline to simplify loop.
        if not source.endswith("\n"):
            source = source + "\n"
        self.source = source
        self.filename = filename
        self.tokens: list[Token] = []
        self.indents: list[int] = [0]  # column stack
        self.line = first_line
        self.col = 1
        self.i = 0  # absolute char index
        # Open brackets, innermost last: (char, line, col). While one is open,
        # newlines and indentation are insignificant (spec 85).
        self.brackets: list[tuple[str, int, int]] = []
        # Comments as (start, end) offsets, for the formatter (spec 104).
        self.comments: list[tuple[int, int]] = []

    # --- public API ---
    def lex(self) -> list[Token]:
        while self.i < len(self.source):
            self._process_line()
        # Close remaining indents.
        while len(self.indents) > 1:
            self.indents.pop()
            self._emit_struct(TokenKind.DEDENT, "")
        self._emit_struct(TokenKind.EOF, "")
        return self.tokens

    # --- helpers ---
    def _emit_struct(self, kind: TokenKind, value: str) -> None:
        self.tokens.append(Token(kind, value, self.line, self.col))

    def _peek(self, off: int = 0) -> str:
        j = self.i + off
        return self.source[j] if j < len(self.source) else ""

    def _advance(self) -> str:
        ch = self.source[self.i]
        self.i += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    # --- line processing ---
    def _process_line(self) -> None:
        # Read leading whitespace, classify the line.
        line_start_i = self.i
        indent_chars: list[str] = []
        while self.i < len(self.source) and self.source[self.i] in (" ", "\t"):
            indent_chars.append(self.source[self.i])
            self.i += 1
            self.col += 1

        # Blank or comment-only line: skip indentation handling, just consume to newline.
        if self.i < len(self.source) and self.source[self.i] in ("\n", "#"):
            # consume to end of line including newline
            self._skip_comment()
            if self.i < len(self.source):
                self._advance()  # newline
            return

        # If EOF reached while scanning indent, just return.
        if self.i >= len(self.source):
            return

        # Indent depth = column position of first non-space char (1-origin minus 1).
        indent_str = "".join(indent_chars)
        # Reject mixed tabs and spaces in the same indent prefix.
        if " " in indent_str and "\t" in indent_str:
            raise LexerError(
                "inconsistent indentation: do not mix tabs and spaces",
                self.line,
                1,
                len(indent_str),
            )
        depth = len(indent_str)

        prev = self.indents[-1]
        if depth > prev:
            self.indents.append(depth)
            self._emit_struct(TokenKind.INDENT, "")
        else:
            while depth < self.indents[-1]:
                self.indents.pop()
                self._emit_struct(TokenKind.DEDENT, "")
            if depth != self.indents[-1]:
                raise LexerError(
                    "inconsistent indentation",
                    self.line,
                    1,
                    depth,
                )

        # Tokenize the rest of the line.
        self._tokenize_line_body()

        # Consume newline if any and emit NEWLINE.
        if self.i < len(self.source) and self.source[self.i] == "\n":
            nl_line, nl_col = self.line, self.col
            self._advance()
            self.tokens.append(Token(TokenKind.NEWLINE, "\\n", nl_line, nl_col))
        else:
            # EOF without newline (shouldn't happen because we appended one)
            self._emit_struct(TokenKind.NEWLINE, "")

        # Avoid lint about unused.
        _ = line_start_i

    def _skip_comment(self) -> None:
        start = self.i
        while self.i < len(self.source) and self.source[self.i] != "\n":
            self._advance()
        if self.i > start:
            self.comments.append((start, self.i))

    def _tokenize_line_body(self) -> None:
        while self.i < len(self.source):
            ch = self.source[self.i]
            if ch == "\n":
                if not self.brackets:
                    return
                self._advance()
                continue
            if ch == "#":
                self._skip_comment()
                continue
            if ch in (" ", "\t"):
                self._advance()
                continue
            start_line, start_col, start = self.line, self.col, self.i
            if ch == '"' or (ch in "fbr" and self._peek(1) == '"'):
                self._read_string(start_line, start_col)
            elif ch.isalpha() or ch == "_":
                self._read_ident(start_line, start_col)
            elif ch in _DIGITS:
                self._read_number(start_line, start_col)
            else:
                self._track_bracket(ch, start_line, start_col)
                self._read_operator(start_line, start_col)
            self.tokens[-1].start, self.tokens[-1].end = start, self.i
        if self.brackets:
            opener, line, col = self.brackets[-1]
            raise LexerError(f"'{opener}' was never closed", line, col, 1)

    _CLOSERS = {")": "(", "]": "[", "}": "{"}

    def _track_bracket(self, ch: str, line: int, col: int) -> None:
        if ch in "([{":
            self.brackets.append((ch, line, col))
        elif ch in self._CLOSERS and self.brackets:
            opener, o_line, _ = self.brackets.pop()
            if opener != self._CLOSERS[ch]:
                where = "" if o_line == line else f" on line {o_line}"
                raise LexerError(f"closing '{ch}' does not match '{opener}'{where}", line, col, 1)
        # A closer with nothing open is left to the parser.

    def _read_ident(self, line: int, col: int) -> None:
        start = self.i
        while self.i < len(self.source):
            c = self.source[self.i]
            if c.isalnum() or c == "_":
                self._advance()
            else:
                break
        text = self.source[start : self.i]
        kind = KEYWORDS.get(text, TokenKind.IDENT)
        self.tokens.append(Token(kind, text, line, col))

    def _read_number(self, line: int, col: int) -> None:
        start = self.i

        # --- Prefixed integers: 0x.. / 0o.. / 0b.. ---
        if self.source[self.i] == "0" and self.i + 1 < len(self.source):
            prefix = self.source[self.i + 1]
            base_digits: str | None = None
            if prefix in ("x", "X"):
                base_digits = "0123456789abcdefABCDEF"
            elif prefix in ("o", "O"):
                base_digits = "01234567"
            elif prefix in ("b", "B"):
                base_digits = "01"
            if base_digits is not None:
                self._advance()  # '0'
                self._advance()  # prefix char
                # Underscore right after the prefix is not allowed.
                if self.i < len(self.source) and self.source[self.i] == "_":
                    raise LexerError(
                        "underscore not allowed right after numeric prefix",
                        self.line,
                        self.col,
                        1,
                    )
                self._read_digit_run(base_digits)
                # At least one base digit is required.
                if self.i - start <= 2:
                    raise LexerError(
                        f"missing digits after '0{prefix}'",
                        line,
                        col,
                        self.i - start,
                    )
                text = self.source[start : self.i]
                self.tokens.append(Token(TokenKind.INT, text, line, col))
                return

        # --- Decimal integer part (with underscores) ---
        self._read_digit_run("0123456789")

        is_float = False
        # Fractional part: '.' followed by a digit.
        if (
            self.i < len(self.source)
            and self.source[self.i] == "."
            and self.i + 1 < len(self.source)
            and self.source[self.i + 1] in _DIGITS
        ):
            is_float = True
            self._advance()  # consume '.'
            self._read_digit_run("0123456789")

        # --- Exponent part: e/E [ +/- ] digits ---
        if self.i < len(self.source) and self.source[self.i] in ("e", "E"):
            j = self.i + 1
            if j < len(self.source) and self.source[j] in ("+", "-"):
                j += 1
            if j < len(self.source) and self.source[j] in _DIGITS:
                is_float = True
                self._advance()  # 'e'/'E'
                if self.source[self.i] in ("+", "-"):
                    self._advance()  # sign
                self._read_digit_run("0123456789")

        text = self.source[start : self.i]
        digits = text.replace("_", "")
        if not is_float and len(digits) > 1 and digits[0] == "0" and digits.strip("0") != "":
            # Python 3 rejects these too; int(text, 0) would crash on them.
            raise LexerError(
                "leading zeros are not allowed in a decimal literal; write 0o7 for octal",
                line, col, len(text),
            )
        self.tokens.append(
            Token(TokenKind.FLOAT if is_float else TokenKind.INT, text, line, col)
        )

    def _read_digit_run(self, digits: str) -> None:
        """Consume a run of `digits` characters allowing single underscores
        between digits. Rejects leading/trailing/consecutive underscores."""
        while self.i < len(self.source):
            c = self.source[self.i]
            if c in digits:
                self._advance()
            elif c == "_":
                # Underscore must be surrounded by valid digits.
                prev = self.source[self.i - 1] if self.i > 0 else ""
                nxt = self.source[self.i + 1] if self.i + 1 < len(self.source) else ""
                if prev not in digits or nxt not in digits:
                    raise LexerError(
                        "invalid underscore placement in numeric literal",
                        self.line,
                        self.col,
                        1,
                    )
                self._advance()
            else:
                break

    _ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "0": "\0"}

    def _read_string(self, line: int, col: int) -> None:
        """A string literal: `"..."` on one line or in triple quotes over
        several, with an optional prefix `f` (spec 34), `r` (spec 93) or `b` (spec 94)."""
        prefix = "" if self.source[self.i] == '"' else self._advance()
        triple = self.source.startswith('"""', self.i)
        quote = '"""' if triple else '"'
        self._skip(len(quote))
        # What the literal is made of: ("src", char) as written, ("esc", char)
        # from an escape, and ("expr" | "spec", source) of an f-string.
        items: List[Tuple[str, str, int, int]] = []
        while not self.source.startswith(quote, self.i):
            if self.i >= len(self.source) or (self.source[self.i] == "\n" and not triple):
                raise LexerError("unterminated f-string" if prefix == "f" else "unterminated string literal",
                                 line, col, len(prefix + quote))
            c, at = self.source[self.i], (self.line, self.col)
            if c == "\\" and prefix != "r":
                items.append(("esc", self._read_escape(in_bytes=prefix == "b"), *at))
            elif prefix == "f" and c in "{}" and self._peek(1) == c:
                self._skip(2)
                items.append(("src", c, *at))
            elif prefix == "f" and c == "}":
                raise LexerError("single '}' in f-string (use '}}')", *at, 1)
            elif prefix == "f" and c == "{":
                items.extend(self._read_placeholder())
            elif prefix == "b" and not c.isascii():
                raise LexerError("b\"...\" can contain only ASCII characters; write other bytes as `\\xNN`",
                                 *at, 1)
            else:
                items.append(("src", self._advance(), *at))
        self._skip(len(quote))
        if triple:
            items = _dedent(items)
        if prefix != "f":
            token = TokenKind.BYTES if prefix == "b" else TokenKind.STRING
            self.tokens.append(Token(token, "".join(text for _, text, _, _ in items), line, col))
            return
        parts: List[Tuple[str, str, int, int]] = []
        for kind, text, t_line, t_col in items:
            if kind in ("expr", "spec"):
                parts.append((kind, text, t_line, t_col))
            elif parts and parts[-1][0] == "lit":
                parts[-1] = ("lit", parts[-1][1] + text, *parts[-1][2:])
            else:
                parts.append(("lit", text, t_line, t_col))
        self.tokens.append(Token(TokenKind.FSTRING, "", line, col, parts=parts))

    def _skip(self, n: int) -> None:
        for _ in range(n):
            self._advance()

    def _read_escape(self, in_bytes: bool) -> str:
        """The character an escape stands for, with the cursor at the `\\`."""
        line, col, start = self.line, self.col, self.i
        self._advance()
        esc = self.source[self.i] if self.i < len(self.source) else ""
        if esc in self._ESCAPES and esc:
            self._advance()
            return self._ESCAPES[esc]
        if esc == "x":
            m = _HEX_ESCAPE.match(self.source, start)
            if m is None:
                raise LexerError("`\\x` needs two hexadecimal digits", line, col, 2)
            code = int(m[1], 16)
            if code > 0x7F and not in_bytes:
                raise LexerError(f"`{m[0]}` is not ASCII; write the character as `\\u{{{code:x}}}`", line, col, 4)
        elif esc == "u" and not in_bytes:
            m = _UNICODE_ESCAPE.match(self.source, start)
            if m is None:
                raise LexerError("`\\u` needs 1 to 6 hexadecimal digits in braces, like `\\u{1F600}`", line, col, 2)
            code = int(m[1], 16)
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                raise LexerError(f"`{m[0]}` is not a Unicode character", line, col, len(m[0]))
        else:
            raise LexerError(f"unknown escape sequence: \\{esc}" if esc != "\n"
                             else "a line cannot end with `\\` in a string", line, col, 2 if esc != "\n" else 1)
        self._skip(len(m[0]) - 1)
        return chr(code)

    def _read_placeholder(self) -> List[Tuple[str, str, int, int]]:
        """`{expr}` or `{expr:spec}` of an f-string, with the cursor at `{`.
        Nested brackets and string literals are skipped over, so
        `f"{d["a"]}"` works."""
        def unterminated() -> LexerError:
            return LexerError("unterminated '{' in f-string", e_line, e_col - 1, 1)

        self._advance()
        e_line, e_col = self.line, self.col
        depth = 0
        src: list[str] = []
        spec: Optional[Tuple[str, str, int, int]] = None
        while True:
            if self.i >= len(self.source) or self.source[self.i] == "\n":
                raise unterminated()
            d = self.source[self.i]
            if d == "}" and depth == 0:
                self._advance()
                break
            if d == ":" and depth == 0:
                self._advance()
                s_line, s_col, start = self.line, self.col, self.i
                while self.i < len(self.source) and self.source[self.i] not in '"\n}':
                    if self.source[self.i] == "{":
                        raise LexerError("a format spec cannot contain `{`", self.line, self.col, 1)
                    self._advance()
                spec = ("spec", self.source[start:self.i], s_line, s_col)
                continue   # at `}`, or an unterminated `{`
            if spec is not None:   # stopped at a quote
                raise unterminated()
            if d in "([{":
                depth += 1
            elif d in ")]}":
                depth -= 1
            elif d == '"':
                # Copy a nested string literal verbatim.
                src.append(d)
                self._advance()
                while self.i < len(self.source) and self.source[self.i] not in '"\n':
                    if self.source[self.i] == "\\":
                        src.append(self.source[self.i])
                        self._advance()
                    src.append(self.source[self.i])
                    self._advance()
                if self.i >= len(self.source) or self.source[self.i] != '"':
                    # Most likely a missing `}` before the closing quote.
                    raise unterminated()
            src.append(self.source[self.i])
            self._advance()
        text = "".join(src)
        if not text.strip():
            raise LexerError("empty expression in f-string", e_line, e_col - 1, 2)
        return [("expr", text, e_line, e_col)] + ([spec] if spec is not None else [])

    def _read_operator(self, line: int, col: int) -> None:
        ch = self.source[self.i]
        nxt = self._peek(1)
        two = ch + nxt
        two_char = {
            "->": TokenKind.ARROW,
            "==": TokenKind.EQ,
            "!=": TokenKind.NE,
            "<=": TokenKind.LE,
            ">=": TokenKind.GE,
            "<<": TokenKind.LSHIFT,
            ">>": TokenKind.RSHIFT,
            "+=": TokenKind.PLUS_ASSIGN,
            "-=": TokenKind.MINUS_ASSIGN,
            "*=": TokenKind.STAR_ASSIGN,
            "/=": TokenKind.SLASH_ASSIGN,
            "%=": TokenKind.PERCENT_ASSIGN,
            "&=": TokenKind.AMP_ASSIGN,
            "|=": TokenKind.PIPE_ASSIGN,
            "^=": TokenKind.CARET_ASSIGN,
        }
        one_char = {
            "(": TokenKind.LPAREN,
            ")": TokenKind.RPAREN,
            "[": TokenKind.LBRACK,
            "{": TokenKind.LBRACE,
            "}": TokenKind.RBRACE,
            "]": TokenKind.RBRACK,
            ",": TokenKind.COMMA,
            ":": TokenKind.COLON,
            ".": TokenKind.DOT,
            "=": TokenKind.ASSIGN,
            "+": TokenKind.PLUS,
            "-": TokenKind.MINUS,
            "*": TokenKind.STAR,
            "/": TokenKind.SLASH,
            "%": TokenKind.PERCENT,
            "<": TokenKind.LT,
            ">": TokenKind.GT,
            "&": TokenKind.AMP,
            "|": TokenKind.PIPE,
            "^": TokenKind.CARET,
            "~": TokenKind.TILDE,
            "?": TokenKind.QUESTION,
        }
        three = two + self._peek(2)
        three_char = {"<<=": TokenKind.LSHIFT_ASSIGN, ">>=": TokenKind.RSHIFT_ASSIGN}
        if three in three_char:
            for _ in three:
                self._advance()
            self.tokens.append(Token(three_char[three], three, line, col))
            return
        if two in two_char:
            self._advance()
            self._advance()
            self.tokens.append(Token(two_char[two], two, line, col))
            return
        if ch in one_char:
            self._advance()
            self.tokens.append(Token(one_char[ch], ch, line, col))
            return
        raise LexerError(f"unexpected character: {ch!r}", line, col, 1)


def tokenize(source: str, filename: str = "<input>", first_line: int = 1) -> list[Token]:
    """Convenience entry point used by tests and downstream stages."""
    return Lexer(source, filename, first_line).lex()
