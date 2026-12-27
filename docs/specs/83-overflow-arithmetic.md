# 83. Integer overflow policy and overflow-aware arithmetic

Issue: #21

## Context

`+`, `-`, and `*` have always wrapped, but only as a side effect of how irgen
emits them. Spec 42 and spec 80 noted the behaviour and left the policy to
#21. Code that must notice an overflow (sizes, money, parsers) had to test the
operands by hand.

## Goals

- State the default: what an overflowing `+`, `-`, or `*` does
- `checked_add` / `checked_sub` / `checked_mul`: detect an overflow
- `saturating_add` / `saturating_sub` / `saturating_mul`: clamp it
- All integer types (spec 80)

## Decision: operators wrap

`+`, `-`, `*`, and unary `-` wrap in two's complement at the type's width, in
every build and at every optimization level. The result is defined behaviour:
irgen never emits `nsw` / `nuw` (spec 70).

The alternative is a trap by default, as in Swift or in debug builds of Rust.
It was rejected because:

- Existing programs and the stdlib rely on wrapping (hashes, PRNGs, checksums).
- An overflow is a data problem more often than a bug, and a panic cannot be
  caught (spec 79). An `Option` composes with `?`.
- Behaviour that differs between build modes hides bugs until release.

Integer division still panics on `MIN / -1` (spec 42): wrapping there is
almost never intended, and the CPU instruction is undefined or traps.

There is no `wrapping_add`: it would be another name for `+`.

## Builtins

```
checked_add(a: T, b: T) -> Option[T]        saturating_add(a: T, b: T) -> T
checked_sub(a: T, b: T) -> Option[T]        saturating_sub(a: T, b: T) -> T
checked_mul(a: T, b: T) -> Option[T]        saturating_mul(a: T, b: T) -> T
```

`T` is any integer type; both arguments have the same one.

- `checked_*` is `Some(r)` with the exact result, or `None` if it does not fit.
- `saturating_*` is the exact result clamped to `T`'s minimum and maximum. An
  unsigned subtraction clamps to 0.
- Literals are typed as for `a + b`: `checked_add(x, 1)` with `x: u8` makes `1`
  a `u8`. If both are literals they take the expected type
  (`n: u8 = saturating_add(250, 10)`).

```rw
def area(w: i32, h: i32) -> Option[i32]:
    return checked_mul(w, h)
```

## Errors

| Case | Message |
|---|---|
| argument count | `checked_add takes 2 arguments, got 1` |
| other types, or two different ones | ``checked_add requires the same integer type for both arguments, found `u8` and `int` `` (with a conversion hint) |

## Implementation

- sema: `_check_overflow_arith`. The operand typing of binary operators moved
  into `_check_operands`, which both use.
- irgen: `llvm.{s,u}{add,sub,mul}.with.overflow`, then a `select` on the
  overflow bit; no branches and no runtime calls.

## Non-Goals

- A compiler flag that makes the operators trap
- Checked division, shifts, negation, and conversions
- Overflow-aware `float` operations
