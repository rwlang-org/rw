# 88. Structural `==`, `print`, and `str()`

Issue: #266

## Context

Only scalars, strings, `Bytes`, and enums without payloads had `==`, and only
scalars and strings could be printed. Comparing two lists, or checking a
returned record with `assert_eq`, needed a hand-written function per type.

## Goals

- `==` / `!=` on `List`, `Dict`, tuples, `Option`, `Result`, enums, and records
- `print`, `str()`, and f-strings on the same types
- `assert_eq` on them, showing both values
- An error that names the part of a type that cannot be compared or shown

## Non-Goals

- `<` and the other ordering operators on compound types
- User-defined equality or text (#104)
- An operator for "the same record"
- Text for `Bytes` (#273)
- Compound `Dict` keys (#267)

## Equality

| Type | Equal when |
|---|---|
| `List[T]` | same length, equal elements |
| `Dict[K, V]` | same keys, equal values; insertion order does not matter |
| tuple | equal elements |
| `Option`, `Result`, enum | same variant, equal values |
| record | equal fields |

`a != b` is `not (a == b)`. Elements compare as they do on their own, so a value
that contains NaN is not equal to itself.

A record is a reference, but `==` looks at its fields. Two records of different
classes have different types and cannot be compared.

A literal that does not determine its own type takes the type of the other
side, whichever side it is on: `xs == []`, `None == f()`, `f() == Ok(1)`.

## Text

| Value | Text |
|---|---|
| list, dict, tuple | `[1, 2]`, `{"a": 1}`, `(1, "x")` |
| `Option`, `Result` | `Some(1)`, `None`, `Ok(1)`, `Err("no")` |
| enum | `Color.Red`, `Shape.Circle(1.5)` |
| record | `Point(x=1, y=2)` |

A string inside a compound value is quoted, with `\"`, `\\`, `\n`, `\t`, `\r`, and
`\xNN` escapes. A float inside one has the text of `str()`, also under `print`.
Names are written without their module.

## Cycles

Assigning to a field or to a dict entry can make a value contain itself.

- Text shows `Node(...)` or `{...}` in place of a value that is already being
  written. A value that is only shared, not cyclic, is written each time.
- `==` takes a pair that is already being compared as equal. Two cyclic values
  are equal when following the same path in both never finds a difference.

## Implementation

For each compound type in use, the compiler emits an internal function that
compares two values and one that appends a value's text to a string builder in
the runtime (`rw_sb_*`). Elements are read in place, so comparing allocates
nothing, except for the key and value arrays of a dict.

Only types that can contain themselves pay for cycle detection: their functions
keep a frame `{outer frame, a, b}` on the stack, and `rw_visiting` walks the
frames. The walk is linear in the depth.

The functions recurse, so depth is limited by the stack. In a spawned fiber
(64 KiB), a linked list of 400 records could still be compared at `-O0`, and one
of 800 overflowed. `main` runs on the much larger stack of the process.

## `assert_eq`

The arguments must have both `==` and text. A failure prints both texts; when
one is longer than 72 bytes, the text around the first difference follows:

```
rw: assert_eq failed in test_parse (line 12)
  left:  [...]
  right: [...]
  first difference:
  - ...é18", "é19", "é20", "é21"...
  + ...é18", "é19", "é99", "é21"...
```

## Verification

`tests/test_structural.py`: `-O0` and `-O2`, cycles, dict order, NaN, narrow
integers, 40 fibers building and comparing values during collections, and the
output of failed assertions. Example: `examples/structural.rw`.
