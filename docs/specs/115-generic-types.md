# Generic records and enums

## Context

Functions can have type parameters (spec 108), but a type could not: a stack or a tree
had to be written again for each type of element
([#324](https://github.com/rwlang-org/rw/issues/324)).

```rw
class Stack[T]:
    items: List[T]

    def push(self, x: T) -> void:
        self.items = list_push(self.items, x)

enum Tree[T]:
    Leaf
    Node(Tree[T], T, Tree[T])

s: Stack[int] = Stack([])
t = Tree.Node(Tree.Leaf, "a", Tree.Leaf)     # Tree[string]
```

## Goals

- Type parameters on `class` and `enum`, with traits (`[K: Hashable, V]`), also across
  modules.
- Fields, payloads, methods, static methods, and default values that use them.
- Everything that works with records and enums: `match`, `==`, `print`, Dict keys,
  `with`, `for`, methods as values, `spawn`, and `impl`.

## Non-Goals

- Type arguments in an expression: `Stack[int]([])`. It would read like an index. A
  declared variable does the same.
- Type parameters of a method, in addition to those of its class. A top-level function
  can have both.
- `impl[T] Show for Stack[T]`: an `impl` for all types at once. `impl` takes one type,
  such as `Stack[int]`.
- Type parameters on aliases. `type IntStack = Stack[int]` works.

## Rules

- As a type, a generic name needs as many type arguments as it has parameters. They
  cannot be `void`, and must implement the traits.
- `C(...)`, `E.V(...)`, and `C.static(...)` find the type arguments like a call to a
  generic function (spec 108): from the arguments, from the type expected, and then from
  literals and lambdas. `E.V` without values is like `None`: it always takes its type
  from the context. For `==`, `!=`, `in`, and `assert_eq`, that is the other side.
- A pattern `E.V(x)` takes the type arguments of the value matched.
- Two applications are the same type if their arguments are: `Stack[int]` in one module
  is `Stack[int]` in another.
- The methods are checked once, at the class, with every type parameter as a type about
  which only its traits are known.
- A type may contain itself (`Tree[T]` above), but not with ever larger types, as in
  `class N[T]: next: Option[N[List[T]]]`. That would be an infinite number of types, and
  is an error at the declaration.
- `print` shows no type arguments: `Stack(items=[3])`.

## Implementation

- `ClassType` and `EnumType` with `params` are templates, which no value has as its type.
  `apply(args)` gives the type for some arguments, one object for each list of them, so
  that comparing by identity still works. Its fields and payloads are made when they are
  first asked for: a type that contains itself is no special case, and aliases can name
  a type before its fields are known.
- Nothing changes in the code generator: it sees only applied types.
- A method is a generic function with the type parameters of its class. A call
  `s.push(1)` takes the instance for the type arguments of `s`. Methods that are not
  called are not compiled.

## Verification

`tests/test_generic_types.py` and `examples/generic_types.rw`, at `-O0` and `-O2`; the
grammar in spec 02.
