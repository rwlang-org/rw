# match as a value

## Context

`match` was only a statement. To choose a value, a program had to declare a variable
with a dummy value and assign to it in every case
([#13](https://github.com/rwlang-org/rw/issues/13)). How far rw should go toward
"everything is an expression" was open
([#109](https://github.com/rwlang-org/rw/issues/109)); this spec decides it.

```rw
def parse(s: string) -> Result[int, string]:
    n = match str_to_int(s):
        case Some(v): v
        case None: return Err("not a number: " + s)
    return match n:
        case 0: Err("zero")
        case _:
            half = n / 2
            Ok(half)
```

## Decision

| Construct | Gives a value? |
|---|---|
| `a if c else b` | Yes, anywhere in an expression (spec 14) |
| `match` | Yes, after `=` or `return` |
| `if` / `else` blocks | No |
| Blocks in general, and the last line of a function | No |

- **`match` after `=` or `return` only.** Its cases need lines and indentation, which
  have no meaning inside brackets (spec 85). Where a `match` would be part of a larger
  expression, a variable for its value is easier to read anyway.
- **No `if` blocks with a value.** For two short values there is `a if c else b`. For
  several conditions, `match` or a function with `return` does it. A second way to write
  the same thing would not add anything, and the statement `if` keeps its one meaning.
- **`return` stays.** If the last line of a function were its result, `f(x)` at the end
  would mean something else than in the middle, and adding a line after it would change
  the result silently. In a `match` value the reader has already seen the `=`.

## Goals

- `x = match e:`, `x: T = match e:`, `r.f = match e:`, `d[k] = match e:`, and
  `return match e:`, with all patterns of the statement.
- Cases on one line, or as a block that ends with the value.
- Cases that leave: `return`, `break`, `continue`, `panic(...)`.

## Non-Goals

- `match` inside other expressions, as an argument, or after `+=`.
- One-line cases in the statement form.
- `select` as a value.

## Rules

- All values have one type: the one expected (a declared variable, the return type), or
  else that of the first case. The later cases are typed as if it was expected, so
  literals and `None` fit in.
- The cases must cover every value, or it is an error. The statement form only warns
  (spec 75), since doing nothing is a possible meaning there.
- A `case` whose block does not end with a value, and does not leave, is an error.
- Existing programs do not change. A `match` that starts a line is still a statement, and
  the lines in it have no value.

## Implementation

The parser wraps the `match` in a `MatchExpr` and marks the last line of each case with
`Yield`. The checks and the code of the statement are used as they are; a `Yield` stores
into a slot that is read after the match.

## Verification

`tests/test_match_expr.py` and `examples/match_expr.rw`, at `-O0` and `-O2`.
