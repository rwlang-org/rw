# 86. Spawning any function, method, or function value

Issue: #265

## Context

`spawn` accepted only top-level functions returning `int`, `float`, `bool`,
`string`, `Bytes`, or `void`. Errors are values in rw (spec 79), so a function
that can fail returns a `Result`, and exactly those could not be spawned.
Methods and closures had to be wrapped in a top-level function.

## Goals

- A spawned function may return any type
- `spawn obj.method(...)`, `spawn closure(...)`, `spawn record.field(...)`,
  and `spawn pick()(...)`

## Non-Goals

- Spawning builtins and constructors. Wrap the call in a `lambda` or a `def`.
- Awaiting a `Future` more than once
- `await_all` / `await_any` / `await_timeout` on `Future[void]`

## Behaviour

```rw
f = spawn parse("42")              # Future[Result[int, string]]
n = (await f)?
g = spawn server.handle(req)       # a method
h = spawn (lambda_factory())(1)    # a function value
```

- The target, the receiver of a method, and the arguments are evaluated by the
  spawning fiber, as before. Only the call itself runs in the new fiber.
- Defaults and keyword arguments work for methods as they do for functions.
  A function value takes neither, as in a normal call.
- A result has the usual value or reference semantics: a returned record is the
  same object, not a copy.
- An unshadowed builtin name is still `cannot spawn the builtin ...`.

## Implementation

No runtime change. A finished fiber keeps its result in its handle, which has
slots for `i64`, `f64`, `bool`, and `rw_str` (`{len, ptr}`). A result of another
type is **boxed**: the trampoline copies it to the GC heap and returns the box
as the pointer of an `rw_str`, and `await` loads it back.

The GC scans fiber handles (spec 67), so the box, and what it refers to, stays
alive until the result is awaited. It costs one allocation per result, small
next to the fiber's stack.

A method becomes a call of `Class.m` with the receiver as the first argument.
For a function value, the `{code, env}` pair is the first field of the argument
block, and all function values of one type share a trampoline.

## Bug fixed on the way

A program that spawned one function returning `string` and another returning
`Bytes` crashed the compiler, which declared `rw_spawn_str` twice.
