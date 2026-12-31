# Traits

## Context

A generic function (spec 108) knows nothing about its type parameters. It cannot
compare, print, or call a method of a `T`. That `Dict` keys must be hashable was a
rule of the compiler that a program could not state for its own functions
([#104](https://github.com/rwlang-org/rw/issues/104)).

```rw
trait Shape:
    def area(self) -> float

    def describe(self) -> string:            # a default
        return f"area {self.area()}"

class Square:
    side: float

impl Shape for Square:
    def area(self) -> float:
        return self.side * self.side

def total[T: Shape](shapes: List[T]) -> float:
    sum = 0.0
    for s in shapes:
        sum += s.area()
    return sum

def main() -> int:
    print(Square(2.0).describe())            # area 4
    print(total([Square(1.0), Square(2.0)])) # 5
    return 0
```

## Goals

- Declare a set of methods, and implement it for any type, builtin ones too.
- Bounds on type parameters, checked in the function and in its calls.
- Bounds for what the language can do with some types: `==`, `<`, `print`, Dict keys.

## Non-Goals

- Values of "any type that implements `Shape`" (dynamic dispatch). An enum holds
  values of a fixed set of types.
- `impl` for a generic type (`impl[T] Show for List[T]`).
- Implementing the builtin traits, for example to compare records in another way or
  to use them as Dict keys. A record is a reference that can change, and a key must not.
- Traits that need other traits, trait constants, and static methods in traits.

## Nominal, not structural

A type implements a trait if there is an `impl`, not because it happens to have
methods with the right names. The error is then at the `impl` that lacks a method, a
method called `close` that means something else is no accident, and `int` can
implement a trait although it has no methods.

The builtin traits are the exception: they describe rules that exist already
(specs 88 and 90), so a type has them without an `impl`.

## Rules

- The methods of an `impl` have the signature of the trait, with the same parameter
  names, since a call may use them. Neither can have default arguments.
- An `impl` is in the module of the trait or of the type. There is at most one for
  each trait and type, in the whole program. It applies everywhere, also where the
  trait is not imported.
- A type cannot get two members with the same name, from its own class or from two
  traits. So `x.m()` is never ambiguous, and neither is a type parameter with bounds
  that share a method name.
- `x.m` without a call is a value only for records (spec 98).
- `trait`, `impl`, and `Self` are not keywords.

## Implementation

Calls are resolved at compile time. In the definition of a generic function,
`x.area()` has the signature that the trait gives. In an instance, `T` is a real type,
and the call goes directly to its method. A default method is compiled once for each
type that uses it, like an instance with `Self` as its type parameter.

## Verification

`tests/test_traits.py` and `examples/traits.rw`, at `-O0` and `-O2`.
