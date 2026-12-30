# 89. `in` and `not in`

Issue: #268

## Context

`dict_has` and `str_contains` tested membership for two types. For a list it
took a loop.

## Goals

- `x in c` and `x not in c` for `List[T]`, `Dict[K, V]` (keys), and `string`
  (substrings)

## Non-Goals

- `Bytes` (#273) and `Channel` on the right
- Chaining: `a in b in c` is a syntax error, like `a < b < c`
- User-defined containers (#104)

## Rules

- The precedence is that of `==`: `not x in c` is `not (x in c)`, and
  `x | 1 in c` is `(x | 1) in c`. The operators do not associate.
- For a list, `T` must have `==` (spec 88), and elements are compared from the
  front until one is equal.
- The left side is evaluated first, then the right side, each once.
- A literal takes its type from the other side: `b in [1, 2]` with `b: u8`
  makes a `List[u8]`, and `None in xs` takes the element type of `xs`.
- In `for x in xs:`, the `in` belongs to the statement. The iterable is an
  expression, and one that is a `bool` is a type error as before.

## Implementation

The parser makes a `BinOp` with the operator `in` or `not in`. A list search is
an inline loop over the elements with the comparison of spec 88. The other two
call `rw_dict_has` and `rw_str_find`.
