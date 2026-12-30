# 96. `if case`, `while case`, and functions that unwrap

Issue: #274

## Context

`match` needs both arms even when one has nothing to do, a default value takes
five lines, and `?` stops where two functions have different error types.

## Goals

- `if case`, `elif case`, and `while case` with a pattern
- `unwrap_or`, `unwrap`, `expect`
- `map_err`, to convert the error for `?`

## Non-Goals

- Methods on builtin types, `opt.unwrap_or(0)`
- A guard after the pattern, `if case Some(n) = x and n > 0`; the `and` belongs to
  the value
- A default that is only evaluated when needed
- `map`, `and_then`, `ok_or`, and conversions between Option and Result
- An automatic conversion in `?`

## Syntax

```
if case <pattern> = <expr>:
elif case <pattern> = <expr>:
while case <pattern> = <expr>:
```

`case` starts a pattern in `match`, so it does here too, and no word had to be
reserved (`let` would be one). All patterns of `match` are allowed.

They stand for

```
match <expr>:            while true:
    case <pattern>:          match <expr>:
        <block>                  case <pattern>:
    case _:                          <block>
        <else, or nothing>       case _:
                                     break
```

so scopes, `break`, `continue`, and the return check follow from those. A pattern
that always matches would make the second arm unreachable; the error says so in
terms of the statement that was written.

## Functions

They are functions because all operations on builtin types are. The first argument
is an `Option` or a `Result`; `map_err` takes a `Result`.

`unwrap` and `expect` panic (spec 95) and show the error if its type has text.

`map_err(r, f)` has the type `Result[T, F]`, where `F` is what `f` returns. For a
lambda the compiler looks at the type of its body, since no declaration states
it. The body is therefore checked twice, first without an expected type.

A function of the program with one of these names comes first, as in spec 91.
