# 91. Unpacking in `for`, `enumerate`, `zip`, and `dict_items`

Issue: #269

## Context

`a, b = t` unpacks a tuple (spec 37), but a loop over tuples had to index them.
A loop that needs the index counted by hand, and one that needs the values of a
dict looked each key up again.

## Goals

- `for a, b in xs` when the elements of `xs` are tuples
- `enumerate(xs)`, `zip(xs, ys, ...)`, `dict_items(d)`

## Non-Goals

- Nested targets, `for i, (a, b) in ...`
- Lazy versions; they need an iterator protocol (#270)
- `Dict`, `Channel`, or `range` as an argument

## Rules

- The number of names must match the tuple. `_` drops an element, and a name
  may appear once.
- The names belong to the loop, like a single loop variable: another loop may
  use them with other types, and a variable of the same name must have the same
  type.
- Unpacking works for every iterable whose elements are tuples: lists,
  channels, and dicts with tuple keys.
- `for k, v in d` over a dict stays an error unless its keys are pairs, since a
  dict iterates over its keys. The message points to `dict_items`.

## The functions

They are builtins because their types need generics (#105). Each returns a new
list, so they can be used outside a loop, and a loop over `dict_items(d)` may
change `d`. `zip` stops at the shortest argument. A `string` counts as a list of
one-byte strings.

The names are common, so a function of the same name that the program defines or
imports takes precedence.
