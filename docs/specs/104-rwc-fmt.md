# 104. `rwc fmt`

Issue: #44

## Goals

- One layout for rw source: indentation, spaces, blank lines
- `rwc fmt PATH...` rewrites files; `--check` shows a diff and fails, for CI and
  pre-commit hooks; `-` is for editors
- Never change what a program means, and never lose a comment

## Non-Goals

- Options
- Breaking or joining lines, adding or removing parentheses and trailing commas
- Sorting imports, rewriting literals
- Formatting inside f-string braces

## Tokens, not the AST

The issue asked for a formatter that prints the AST. The AST has no comments, no
parentheses, and no spelling of literals (`0xFF`, `1_000`, `r"\d"`), so printing it
would lose what people wrote. The formatter works on the tokens and comments of the
lexer instead and only chooses the whitespace between them.

This also gives a cheap proof. The result is lexed again, and unless its tokens and
comments equal those of the input, `rwc fmt` stops with an internal error and
leaves the file as it was. A file that does not parse is reported and left alone.

## Layout

- Four spaces per block.
- A space around binary operators and after `,` and `:`; none inside brackets, after a
  unary operator, around the `:` of a slice, or around the `=` of a keyword argument.
  The `=` of a parameter's default has spaces.
- Line breaks inside brackets are the author's. A continuation line is indented one
  step more than the line with the opening bracket, and a closing bracket that starts a
  line goes back to that line's indentation. There is no line length limit.
- One blank line before and after a top-level `def`, `class`, or `enum`, with the
  comments directly above it kept attached. Elsewhere blank lines stay, but at most one in
  a row, and none after the line that opens a block.
- Two spaces before a trailing comment. One that was further to the right stays there, so
  comments aligned in a column stay aligned.
- A comment on its own line is indented like the statement below it. At the end of a
  block, one indented like that block stays in it.
- Strings are copied as they are, also over several lines.

Formatting twice gives the same as formatting once.

## Use in CI

```sh
rwc fmt --check src tests
```

The test suite checks `stdlib/` and `examples/` this way.
