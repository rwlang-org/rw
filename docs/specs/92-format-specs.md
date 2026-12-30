# 92. Format specs in f-strings

Issue: #271

## Context

`str(float)` gives the shortest exact text, and there was no way to ask for two
decimals, hexadecimal, or a column of a fixed width.

## Goals

- `{x:spec}` in f-strings with fill, alignment, sign, zero padding, width,
  precision, and the types `d x X o b f e`
- The same text as Python for the specs both have
- A compile error when a spec does not fit the type

## Non-Goals

- A spec computed at run time, `{x:{width}}`
- `g`, `%`, `,`, `#`, `!r`, and `{x=}`
- A precision that cuts a string
- A function `format(x, spec)`

## Rules

```
spec = [[fill]align]["+"]["0"][width]["." precision][type]
```

- The spec starts at the first `:` outside brackets and string literals, and
  runs to the next `}`. A slice, a dict literal, or a lambda therefore works
  inside brackets.
- `fill` is any character except `{`, `}`, `"`, and a newline.
- An unsigned or signed integer of any width takes `d x X o b`. A negative
  number is a sign and its magnitude: `f"{-255:x}"` is `-ff`.
- `f` and `e` need a `float`. A precision needs one of them, since the text
  without a type is that of `str()`.
- Other types that `str()` accepts take only fill, alignment, and width.
- The width counts code points, not bytes or display columns.
- `0` pads after the sign, and needs a number. `inf` and `nan` are padded with
  spaces on the left. It excludes an explicit alignment.

## Implementation

The lexer adds a `spec` part after the `expr` part of the `FSTRING` token. The
parser turns both into a `FormatExpr`, whose spec is checked by the parser for
its form and by sema against the type. The generated code gets the digits from
`str()`, `rw_fmt_radix`, or `rw_fmt_float`, and `rw_fmt_pad` adds the sign and
the padding.

## Verification

`tests/test_format_spec.py` compares about 150 values and specs with Python.
Example: `examples/format_spec.rw`.
