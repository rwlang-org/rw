"""The grammar in docs/specs/02-syntax-and-types.md agrees with the parser."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from hypothesis import given

from rwc.diagnostics import TOO_DEEP, deep_recursion
from rwc.lexer import KEYWORDS, LexerError, Token, TokenKind, tokenize
from rwc.parser import ParserError, parse

from .test_property import damaged_program, examples

REPO = Path(__file__).resolve().parent.parent
DOC = (REPO / "docs" / "specs" / "02-syntax-and-types.md").read_text()
CLASSES = {k.name for k in TokenKind if not k.name.startswith("KW_")}
TEXT_KINDS = {TokenKind.STRING, TokenKind.BYTES, TokenKind.FSTRING, TokenKind.NEWLINE}

# Messages of the rules under "Rules outside the grammar".
EXTRA_RULES = re.compile("|".join([
    "without a default follows", r"cannot have a `\*` parameter", "cannot have a default;", "cannot have default", "unsupported ABI",
    "invalid assignment target", "invalid compound assignment target", "cannot assign to a slice",
    "'spawn' must be followed", "defer must be followed", "positional argument after keyword",
    r"range\(\)", "duplicate variant", "duplicate `case", "mixed match arms", "match on ",
    "a select ", "must be the last arm of a select", "a tuple type needs at least",
    "between Dict type", r"to close (Dict|Channel|tuple|ptr|Callable)\[", "start the parameter type list",
    "invalid expression in f-string", TOO_DEEP,
]))


class Grammar:
    """An EBNF recognizer: `ends(node, i)` is every position a match of `node`
    that starts at token `i` can end at."""

    def __init__(self, text: str) -> None:
        self.toks = re.findall(r'"[^"]*"|\w+|[=;|\[\]{}()]', text)
        self.i = 0
        self.rules: dict[str, tuple] = {}
        while self.i < len(self.toks):
            name = self.next()
            assert self.next() == "=" and name not in self.rules, name
            self.rules[name] = self.alternatives()
            assert self.next() == ";", name

    def next(self) -> str:
        self.i += 1
        return self.toks[self.i - 1]

    def alternatives(self) -> tuple:
        alts = [self.sequence()]
        while self.toks[self.i] == "|":
            self.i += 1
            alts.append(self.sequence())
        return ("alt", *alts)

    def sequence(self) -> tuple:
        items = []
        while (t := self.toks[self.i]) not in ("|", ";", "]", "}", ")"):
            self.i += 1
            if t in ("[", "{", "("):
                items.append(({"[": "opt", "{": "rep", "(": "alt"}[t], self.alternatives()))
                assert self.next() == {"[": "]", "{": "}", "(": ")"}[t]
            else:
                items.append(("word", t[1:-1]) if t[0] == '"' else ("class", t) if t in CLASSES else ("rule", t))
        return ("seq", *items)

    def accepts(self, tokens: list[Token]) -> bool:
        self.input, self.memo = tokens, {}
        with deep_recursion(RuntimeError):
            return len(tokens) in self.ends(("rule", "module"), 0)

    def ends(self, node: tuple, i: int) -> frozenset[int]:
        key = (id(node) if node[0] != "rule" else node[1], i)
        if key not in self.memo:
            self.memo[key] = frozenset(self.match(node, i))
        return self.memo[key]

    def match(self, node: tuple, i: int) -> set[int]:
        kind = node[0]
        if kind == "word" or kind == "class":
            t = self.input[i] if i < len(self.input) else None
            hit = t and (t.kind.name == node[1] if kind == "class" else t.kind not in TEXT_KINDS and t.value == node[1])
            return {i + 1} if hit else set()
        if kind == "rule":
            return set(self.ends(self.rules[node[1]], i))
        if kind == "alt":
            return set().union(*(self.ends(n, i) for n in node[1:]))
        if kind == "opt":
            return {i} | self.ends(node[1], i)
        if kind == "seq":
            at = {i}
            for n in node[1:]:
                at = set().union(*(self.ends(n, j) for j in at))
            return at
        done, new = {i}, {i}  # rep
        while new:
            new = set().union(*(self.ends(node[1], j) for j in new)) - done
            done |= new
        return done


GRAMMAR = Grammar("\n".join(re.findall(r"```ebnf\n(.*?)```", DOC, re.S)))


def _nodes(node):
    yield node
    for n in node[1:]:
        if isinstance(n, tuple):
            yield from _nodes(n)


def test_every_rule_is_defined_and_used():
    used = {n[1] for rule in GRAMMAR.rules.values() for n in _nodes(rule) if n[0] == "rule"}
    assert used | {"module"} == set(GRAMMAR.rules)


def test_every_keyword_is_listed_and_used():
    words = {n[1] for rule in GRAMMAR.rules.values() for n in _nodes(rule) if n[0] == "word"}
    assert set(KEYWORDS) <= words
    listed = re.search(r"### Keywords\n\n```\n(.*?)```", DOC, re.S)[1].split()
    assert sorted(listed) == sorted(KEYWORDS)
    special = DOC.split("### Keywords")[1].split("```")[2].split(" are identifiers")[0]
    assert set(re.findall(r"`(\w+)`", special)) == {w for w in words if re.match(r"\w", w)} - set(KEYWORDS)


def test_every_operator_is_listed_and_used():
    words = {n[1] for rule in GRAMMAR.rules.values() for n in _nodes(rule) if n[0] == "word"}
    operators = {w for w in words if not re.match(r"\w", w)}
    listed = re.search(r"### Operators and punctuation\n\n```\n(.*?)```", DOC, re.S)[1].split()
    assert set(listed) == operators
    for op in operators - set("()[]{}"):
        assert [t.value for t in tokenize(op)][0] == op


def compare(source: str) -> None:
    try:
        tokens = tokenize(source)
    except LexerError:
        return
    in_grammar = GRAMMAR.accepts(tokens)
    try:
        parse(tokens)
    except ParserError as e:
        assert not in_grammar or EXTRA_RULES.search(e.message), f"only the parser rejects this: {e.message}\n{source}"
    else:
        assert in_grammar, f"only the parser accepts this:\n{source}"


@pytest.mark.parametrize("path", sorted([*(REPO / "examples").rglob("*.rw"), *(REPO / "stdlib").rglob("*.rw")]),
                         ids=lambda p: p.name)
def test_programs(path):
    tokens = tokenize(path.read_text())
    parse(tokens)
    assert GRAMMAR.accepts(tokens)


@given(damaged_program())
@examples(300)
def test_damaged_programs(source):
    compare(source)


@pytest.mark.parametrize("body", [
    "x = Some(1)?", "x = (Some(1))?", "a, b = 1, 2", "a, b = (1, 2),", "x: int", "f(a=1, 2)", "f(a=1,)",
    "for a, b in c:\n  pass", "x = [i for i in range(3) if i]", "x = [i for i in a if b if c]", "x = {1: 2,}",
    "x = (1,)", "x = (1, 2,)", "x = a < b < c", "x = not a in b", "x = a not in b", "x = 1 + not a",
    "x = lambda a, b: a if b else lambda: 1", "x = lambda a,: a", "return 1, 2", "return", "x = a[:]", "x = a[]",
    "x = a[1:2:3]", "if case Some(x) = f():\n  g()", "if case Some(x,) = f():\n  g()", "x = -await f()", "defer f()?",
    "with f() as x:\n  g()", "with f() as x, y:\n  g()", "assert a, b, c", "x += 1", "f() += 1", "x.y[1] <<= 1",
    "match x:\n  case 1 | -2:\n    pass\n  case _:\n    pass", "match x:\n  case (1, _) | (a, b.c(d)):\n    pass",
    "match x:\n  case 1 | (1, 2):\n    pass", "match x:\n  case a | b:\n    pass", "match x:\n  pass",
    "select:\n  case chan_recv(c) as v:\n    pass\n  case _:\n    pass", "select:\n  case f(c):\n    pass",
    "x: Callable[[], void] = f", "x: Callable[[int,], void,] = f", "x: tuple[int] = f", "x: Dict[int] = f",
    "x: ptr[int] = f", "x: a.b.c = f", "x = int", "x = int(1)", "x = spawn f()?", "x = spawn f", "x = f\"{a}\"\"b\"",
    "x = a if b", "x = a if b else c if d else e", "import a", "pass", "pass = 1", "break; continue", "x = ~-+1",
])
def test_statements(body):
    compare("def f() -> void:\n" + "".join(f" {line}\n" for line in body.split("\n")))


@pytest.mark.parametrize("source", [
    "", "import a.b as c\n", "import a.b.c\n", "from a import b as c, d\n", "from a import b,\n", "from a import (b)\n",
    "pub def f() -> int:\n  return 1\n", "pub A: int = 1\n", "pub: int = 1\n", "pub import a\n", "pub pub: int = 1\n",
    "pub trait A:\n  pass\n", "pub impl A for B:\n  pass\n", "pub type A = int\npub enum B:\n  C\n", "pub\n", "pub pub def f() -> int:\n  return 1\n",
    "x: int = 1\nimport a\n", "x = 1\n", 'extern "c" def f(a: int,) -> int as "g"\n',
    'extern "c" def f() -> int as "g":\n  return 1\nextern "c" def g() -> void:\n  pass\n',
    'extern "asm" def f(a: int) -> int:\n  "mov {result}, {a}"\n', "type A = List[int]\n",
    "class A:\n  pass\n", "class A:\n  x: int = 1\n  def f(self,) -> int:\n    return 1\n  def g(a: int) -> int:\n    return 1\n",
    "enum A:\n  B\n  C(int, string,)\n", "enum A:\n  B()\n", "enum A:\n  pass\n",
    "def f(a: int, b: int = 1) -> int:\n  return 1\n",
    "def f() -> int: return 1\n", "def f():\n  pass\n", "def f() -> int:\n  # nothing\n", "class A:\n",
    "class A[T, U: x.Show + Eq,]:\n  a: B[T, c.D[int]]\n  def f(self) -> A[T, U]:\n    return self\n", "class A[]:\n  a: B[]\n",
    "def f(*a: int) -> int:\n  return g(*a)\n", "def f(b: int = 1, *a: List[int],) -> int:\n  return g(1, *a, b=2)\n",
    "def f(*a: int, b: int) -> int:\n  return 1\n", "def f(*a: int = 1) -> int:\n  return 1\n",
    'extern "c" def f(*a: int) -> int\n', "trait A:\n  def f(self, *a: int) -> int\n",
    "def f() -> int:\n  def g(*a: int) -> int:\n    return 1\n  return 1\n", "x: int = f(**a)\n", "x: int = (*a)\n",
    "enum A[T]:\n  B(A[T,])\n", "type A = Dict[int]\n", "type A = Channel[a, b]\n", "type A = Callable[a, b]\n",
])
def test_definitions(source):
    compare(source)
