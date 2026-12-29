# 87. Enum payloads and nested patterns

Issue: #264

## Context

Enum variants (spec 77) carried no data, so a value that is "one of several
shapes" (a syntax tree, a protocol message, an error with details) had to be a
record with unused fields. `case Some(1)` was not possible either: `Some`,
`Ok`, and `Err` took only a name.

## Goals

- Variants that carry values: `Circle(float)`, `Rect(int, int)`
- Recursive enums
- Patterns that nest to any depth, for enums, `Option`, `Result`, and tuples
- Exhaustiveness checking for all of them

## Non-Goals

- Named payload fields. Use a record as the payload.
- `==`, `print`, and `str()` on an enum with payloads (#266)
- Generic enums (#105)
- `match` as an expression, guards, and record patterns (#13)
- Reporting a duplicate or unreachable arm among nested patterns

## Syntax

```rw
enum Expr:
    Num(int)
    Add(Expr, Expr)
    Unknown

e = Expr.Add(Expr.Num(1), Expr.Unknown)

match e:
    case Expr.Add(Expr.Num(0), x):
        ...
    case Expr.Num(n):
        ...
    case _:
        ...
```

- A variant with a payload is always written with its arguments; one without
  is written without parentheses.
- A pattern's arguments are patterns: a literal, `_`, a name that binds the
  value, a tuple pattern, or another variant.
- As with tuple patterns (spec 74), patterns joined by `|` cannot bind names,
  and a bound name must be new in the function.

## Option and Result

A match whose arms are all plain (`Some(x)` and `None`, `Ok(x)` and `Err(e)`)
works as before, and leaving one out is an error. When any arm is something
else (`Some(1)`, `None | Some(0)`, `_`), the match follows the rules of a value
match: arms are tried in order, and a missing case is the
`non-exhaustive-match` warning.

## Exhaustiveness

The pattern-matrix check of spec 75 now splits `Option`, `Result`, and enums
into their cases, with one column per payload value. A type with payloads is
split only when some pattern looks inside it, since a recursive enum would
otherwise be split forever. The missing value is shown as a pattern:
`Expr.Add(Expr.Unknown, _)`.

## Representation

An enum with no payload at all stays an `i64` index. If any variant has one, a
value is `{i64 index, i8* box}`. The box is on the GC heap and holds that
variant's values; it is null for a variant without any. The size of the value
does not depend on the variants, so an enum can contain itself.

Values are immutable, so copying shares the box. Building a variant with a
payload costs one allocation.

A pattern is compiled to one branch per test. A payload is read only after its
index matched, since another variant's box has a different layout, or is null.
