# 85. Multi-line expressions inside brackets, and trailing commas

Issue: #263

## Context

A statement had to fit on one line, even inside brackets. Long lists, calls,
and signatures could not be wrapped, and a formatter (#44) could not wrap them
either.

## Goals

- Inside `()`, `[]`, and `{}`, a newline does not end the statement
- A trailing comma is allowed in every bracketed, comma-separated list

## Non-Goals

- `\` line continuation. Put the expression in parentheses.
- Newlines inside a string literal or inside the `{...}` of an f-string
- `from m import (a, b)`. It would be new syntax, not a wrapped line.
- A trailing comma without brackets (`return a, b,`)

## Behaviour

```rw
def total(
    a: int,
    b: int = 2,  # comments are fine
) -> int:
    return (a
            + b)
```

- While a bracket is open, newlines, blank lines, comments, and indentation
  have no meaning. The indentation of the statement's first line is what counts
  for the block structure.
- A trailing comma is allowed in arguments, parameters, `range(...)`, list,
  dict, and tuple literals, tuple patterns, and the type arguments of
  `tuple`, `Dict`, `Result`, and `Callable`.
- `(x,)` is an error, since a tuple has at least two elements. A lone comma
  (`[,]`) is an error too.

## Errors

An unclosed bracket makes the rest of the file part of the statement, so
the parser would report it far from the mistake. The lexer therefore tracks
brackets itself:

| Source | Error | Position |
|---|---|---|
| `print((1)` | `'(' was never closed` | the innermost bracket still open |
| `[1, 2)` | `closing ')' does not match '['` (with `on line N` if it was opened on another line) | the closing bracket |

A closing bracket with nothing open is left to the parser, as before.

## Implementation

- `rwc/lexer.py`: a stack of open brackets. While it is not empty, a newline
  is skipped like a space, so no NEWLINE / INDENT / DEDENT token is produced.
- `rwc/parser.py`: `_next_item(closer)` handles the separator and the trailing
  comma.
