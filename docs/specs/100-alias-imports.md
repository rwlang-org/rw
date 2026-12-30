# 100. Importing type aliases

Issue: #280

## Context

Spec 17 kept aliases inside their module. A library that names a type, such as
`type Handler = Callable[[Request], Response]`, could not offer the name, and its
users wrote the type again.

## Goals

- `m.H`, and `from m import H [as J]`
- An alias works without importing the types it is made of
- Suggestions for a mistyped name

## Non-Goals

- An alias as a constructor or as the prefix of an enum variant
- Forward references between aliases
- Private names (#101)

## Rules

An alias is resolved in the module that declares it, so its names mean what they
mean there. What the importer sees is the resulting type; error messages show that
type, not the alias.

The aliases of a module are resolved after those of the modules it imports. Import
cycles are errors, so there is always such an order.

An imported alias follows the rules of other imported names: a clash with a
function, type, or constant of the module, or with another import, is an error.

`m.X` where `m` has no such type now reads ``module 'm' has no type `X` ``, and
`from m import X` reads ``module 'm' has no function, type, or constant `X` ``. Both
suggest close names.
