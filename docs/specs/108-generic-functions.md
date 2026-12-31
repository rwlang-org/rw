# Generic functions

## Context

`List[T]`, `Option[T]`, and the other built-in containers take any type, but a
function of the program could not: a `map` over `List[int]` had to be written
again for `List[string]`
([#105](https://github.com/rwlang-org/rw/issues/105)).

```rw
def map[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    return [f(x) for x in xs]

def first[T](xs: List[T]) -> Option[T]:
    for x in xs:
        return Some(x)
    return None

def main() -> int:
    print(map([1, 2], lambda x: x * 10))     # [10, 20]
    print(map([1, 2], lambda x: str(x)))     # ["1", "2"]
    print(first(["a", "b"]))                 # Some("a")
    return 0
```

## Goals

- Type parameters on top-level functions, also across modules.
- Calls that do not name the types.
- Errors in a generic function are reported at its definition, whether it is
  called or not, and errors in a call are reported at the call.

## Non-Goals

- Generic records and enums ([#324](https://github.com/rwlang-org/rw/issues/324)).
- Bounds, such as "a `T` that can be compared". They need traits
  ([#104](https://github.com/rwlang-org/rw/issues/104)).
- Type parameters on methods, nested functions, and `extern "c"` functions.
- Naming the types in a call (`f[int](x)`). A declared variable does the same.

## Rules

- `def f[T, U](...)`. A type parameter cannot have the name of a type, and must be
  in the type of a parameter or in the return type; otherwise no call could
  determine it.
- The body is checked once with every type parameter as a type of its own that
  nothing is known about. A value of that type can be stored, passed on, and
  returned.
- A type parameter cannot be `void`.

## Finding the types

For a call, in this order:

1. The arguments that have a type of their own, from left to right.
2. The type expected for the result, as for `[]` and `None`
   ([spec 22](22-generic-list.md), [spec 30](30-generic-option-result.md)).
3. The other arguments: integer literals, list, dict, and tuple literals, `Some`,
   `Ok`, `Err`, lambdas, and generic functions used as values. A lambda waits until
   the types of its parameters are known. What it returns then gives further types.

So in `x: u8 = id(3)` the literal is a `u8`, and in `map(xs, lambda x: str(x))` `T`
comes from `xs` and `U` from the lambda.

`None`, `[]`, `{}`, `list_new()`, `dict_new()`, `chan_new()`, and `ptr_null()` never
decide a type. If nothing else does, the call is an error, not a guess.

If a type does not fit, the error says where the others came from:

```
error: argument 2 of `pair`: expected `float`, found `string`
 help: `T` is `float`, from argument 1
```

## Compilation

Monomorphization: the function is checked and compiled again for each set of types it
is used with, as `map[int, string]`. Values keep their normal representation, and
calls are direct. The alternative, one body that works through a table of
operations, would need every value to have the same size, and boxing for that.

- Equal sets of types share one instance, across modules.
- A generic function that is never called is checked but not compiled.
- A function that calls itself with a larger type each time (`f([x])` in `f`) would
  need an infinite number of instances. It is an error after 64 steps.

## Verification

`tests/test_generics.py` and `examples/generics.rw`, at `-O0` and `-O2`.
