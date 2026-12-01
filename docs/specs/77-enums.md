# 77. Enums

Issue: #13

## Goals

- A module-level `enum Name:` declaration with one variant name per line.
- Variants are values of the enum type, written `Name.Variant` (or
  `mod.Name.Variant` for an enum of an imported module).
- `==` / `!=` between two values of the same enum.
- `case Name.Variant:` patterns in a value match (spec 38), also inside
  tuple patterns (spec 74), joined by `|` like literals.
- The exhaustiveness check (spec 75) treats an enum as a finite set: a
  match that names every variant is exhaustive and counts as returning.

## Non-Goals

- Variants with payloads (`Shape.Circle(r)`), i.e. algebraic data types.
  This needs a tagged layout per enum and destructuring patterns; a later
  spec.
- `print`, `str()`, and f-string formatting of an enum value. Write a
  `match` that returns the name.
- Ordering (`<`), arithmetic, and conversion to or from `int`.
- Enums as `Dict` keys.
- Explicit variant values (`Red = 1`) and methods on enums.

## Syntax

```rw
enum Light:
    Red
    Yellow
    Green

def label(l: Light) -> string:
    match l:
        case Light.Red:
            return "stop"
        case Light.Yellow | Light.Green:
            return "caution or go"
```

`enum` is a new keyword. The body is an indented block with one identifier
per line; blank lines are allowed. An enum needs at least one variant, and a
variant name may appear only once.

An enum is a type name like a record (spec 20): it can be used in
annotations, fields, `List[Light]`, `Option[Light]`, tuples, and so on, and
it is imported the same way (`from m import Light`, `m.Light`,
`m.Light.Red`). An enum and a class, function, or constant of the same name
in one module clash.

## Semantics and representation

A value is the index of its variant in declaration order, an `i64`. The
type checker keeps enums apart from `int` and from each other, so the index
is never visible to programs.

`Light.Red` is compiled like a module constant (spec 35): sema records a
synthetic constant whose value is the index, and irgen emits that integer in
place. Equality and pattern tests are integer compares. No runtime support
is needed.

Calling an enum (`Light()`) is an error that suggests a variant.

## Exhaustiveness

The pattern-matrix check of spec 75 splits an enum column into its
variants, the same way it splits `bool` into `true` and `false`. The missing
value is shown as `Light.Green`, and inside a tuple as
`(Light.Green, false)`.

## Design notes

- Enums live in the same per-module type table as records. That gives the
  name-clash checks, `from` imports, and qualified type names for free.
- The index representation is what a later payload-carrying enum would use
  for its tag, so adding payloads keeps the tag compare unchanged.
