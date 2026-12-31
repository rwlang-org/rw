# Variadic parameters

## Context

[#17](https://github.com/rwlang-org/rw/issues/17) asked for default values, keyword
arguments, and `*args`. The first two are [spec 41](41-default-keyword-args.md). This is
the last part.

```rw
def join(sep: string, *parts: string) -> string:
    return str_join(parts, sep)

join("-", "a", "b", "c")
words = ["a", "b"]
join("-", *words)
```

## Goals

- `*name: T` as the last parameter of a top-level function or a method, also of a generic
  one. In the function, `name` is a `List[T]`.
- `*xs` in a call, for a list that exists already.

## Non-Goals

- `**kwargs`: without a type for each name, the values would have to be of one type, and
  a `Dict` parameter already does that.
- Values of different types. A tuple or an enum says which.
- `f(1, *xs)` where both are for the variadic parameter, and `*xs` for ordinary
  parameters. How many values `xs` has is not known when compiling.
- Nested functions, lambdas, methods of traits, `extern "c"`, and builtins such as
  `print`. An f-string prints several values.

## Rules

- The parameter has no default. Without arguments it is an empty list.
- Positional arguments fill the parameters from the left, also those with a default, and
  the rest go into the list. So `log(level: string = "info", *words: string)` called as
  `log("a", "b")` has the level `a`.
- Keyword arguments work for the other parameters. The variadic one cannot be named.
- As a function value, the parameter is an ordinary one: `join` is a
  `Callable[[string, List[string]], string]`.

## Implementation

As with keyword arguments, sema rewrites the call. The arguments left over become a list
literal, and `*xs` becomes `xs`; after that it is a call with one list argument. Type
inference, `spawn`, and the code generator need no change.

## Verification

`tests/test_variadic.py`, `examples/variadic.rw`, and the grammar in spec 02.
