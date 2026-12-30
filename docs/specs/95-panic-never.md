# 95. `panic`, `Never`, and `while true:`

Issue: #277

## Context

A function that ends in an endless loop or in `os_exit` needed a `return` that
never ran, and there was no way to stop with a message other than
`assert false, msg`, which the return check did not understand.

## Goals

- `panic(msg)`
- `-> Never` for functions that do not come back; `panic` and `os_exit` have it
- `while true:` without `break` ends a path

## Non-Goals

- Recovering from a panic; an error to be handled is a `Result` (spec 79)
- `Never` as a type of values: in fields, containers, `Callable`, and nested
  `def`s, or `panic(...)` as an operand of `if`/`else` expressions
- Conditions that are always true other than the literal `true`
- Warnings about statements that cannot run

## Rules

The return check asks whether a block can reach its end. It cannot when one of
its statements is

- a `return`,
- an `if` or `match` of which no branch can,
- a `while true:` that no `break` leaves,
- a call, as a statement of its own, of a function declared `-> Never`.

A `break` counts wherever it stands in the loop, also after a `return`. One that
belongs to an inner loop does not count.

`-> Never` is a promise, and the compiler checks it: the function has no
`return`, and its body cannot reach its end. For `extern` functions it is taken
on trust, like the rest of their signature.

`Never` is allowed in user functions because wrappers around `os_exit` that
print a message or usage text are common, and the check would stop at them.
It is a name, not a keyword; a class or alias `Never` of the program comes first.
So does a function `panic`, as with the builtins of spec 91.

`panic` writes `rw: panic in <function> (line N): <msg>` and exits with status 1,
like a failed `assert`. `defer`s do not run and other fibers are not waited for.

## Implementation

A function declared `-> Never` has the return type `void` and a flag in its
signature. The generated code is that of a `void` function, so function values
and `spawn` need nothing new; both show the function as returning `void`.
