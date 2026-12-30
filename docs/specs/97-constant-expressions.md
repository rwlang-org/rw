# 97. Constant expressions, and constants of immutable types

Issue: #275

## Context

A constant and a default value had to be one literal (specs 35 and 41). `64 * 1024`
was written as `65536`, one constant could not be built from another, and an
enum value or a list could not be a constant at all.

## Goals

- Operators, other constants, and `if`/`else` in constants and default values
- Constants of enum, `List`, tuple, `Option`, `Result`, and `Bytes` types
- Errors at compile time for what would go wrong at run time

## Non-Goals

- Calls, also of builtins and conversions such as `u8(x)`; f-strings
- Constants that can be changed or have identity: `Dict`, records, functions
- Indexing and slicing in constant expressions
- Constants as `match` patterns

## Rules

An expression is checked like any other, with the declared type as the expected
type, and then computed. Results agree with the running program, with one
exception: `+`, `-`, `*`, and unary `-` on integers must not overflow. At run
time they wrap, but a constant that does so is a mistake. `<<` drops the high bits
as usual, so that `1 << 63` can be written. A shift count outside of the type is
unspecified at run time and an error here. `float` follows IEEE 754, so
`1.0 / 0.0` is `inf`.

`and`, `or`, and `if`/`else` compute only the side they need.

Constants are computed when first needed, across modules. A cycle is reported at
the constant where it closes, and constants that depend on a broken one are not
reported again.

A default value is computed once, in the module that defines the function, so a
caller with a constant of the same name does not change it.

## Representation

The compiler places lists, strings, and the values of enum variants in read-only
data, and a use of the constant is the value that points there. This was chosen
over building the value at each use, which allocates in loops, and over building
it at startup, which needs an order between modules and costs time in programs
that do not use it.

This is safe because these types are immutable. The capacity of a constant list
equals its length, so `list_push` copies it. The GC does not scan or free
read-only data, and such data never points to the heap.

## Implementation

`consteval.py` computes a checked expression. Sema replaces the expression by a
`ConstValue` node with the result, which also serves as the inserted default
argument. The parser no longer restricts the expression, so its two errors
("must be a literal") are now reported by sema with the part that is not constant.
