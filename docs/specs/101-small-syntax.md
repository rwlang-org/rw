# 101. `pass`, `<<=` / `>>=`, and three things left out

Issue: #281

## Goals

- `pass`
- `x <<= n` and `x >>= n`, on every target of the other compound assignments
- Errors that say what to write instead of `a < b < c` and `x ** y`

## Non-Goals

- `**`, chained comparisons, labelled `break` / `continue` (see below)

## `pass`

A line that is exactly `pass` is a statement that does nothing. It leaves nothing in
the AST. Like `select`, it is not a keyword: programs that use `pass` as a name keep
working. A block must still contain something, so a forgotten body stays an error.

A `class` body may be `pass` alone: a record without fields.

## `<<=` and `>>=`

They desugar like the other compound assignments (spec 27).

## Left out

**`**`** on `int` would need a rule for negative exponents and would overflow
soon. `x * x` covers most integer uses, and `pow` the floats.

**Chained comparisons.** `a < b < c` would evaluate `b` once in the middle of two
comparisons, a second meaning for the same operators. `and` says it plainly.

**Labels.** A function and `return` leave any number of loops, and `return` also
runs the `with` and `defer` cleanups.
