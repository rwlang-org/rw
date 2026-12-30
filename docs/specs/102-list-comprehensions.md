# 102. List comprehensions

Issue: #279

## Context

Lists are immutable, so mapping or filtering one took a loop with
`out = list_push(out, ...)`, which copies the list on every round.

## Goals

- `[e for x in xs]` and `[e for x in xs if cond]`
- Every iterable of `for`, with unpacking
- The element type comes from `e`, or from the expected type as in a list literal

## Non-Goals

- Several `for` or `if` clauses. A nested loop reads better as a loop, and `and`
  joins conditions. Both are errors that say so.
- Dict comprehensions. Dicts are mutable, so a loop with `d[k] = v` is as short and
  copies nothing.
- Generator expressions
- Comprehensions in constants

## Rules

The iterable is evaluated once, outside the scope of the variables. For each
element `cond` is evaluated, then `e`. As in Python, the expression after `in` cannot
be a bare `a if c else b`, because `if` starts the filter; parentheses allow it.

The variables hide outer ones of the same name, whatever their type. This differs
from `for`, where a clash of types is an error: a comprehension is an expression, and
its names should not depend on the function around it. In a closure this also holds
for names the closure would capture.

`e` may contain `?`, `await` and `spawn`. `?` returns from the function and drops the
unfinished list.

## Compilation

The parser makes a `ForEach` whose body is one internal statement, `CompAppend`, so
all iterables share the code of `for`. `range(...)` is lowered to a `while` there, on
the statement level; here it stays an expression, `RangeExpr`, that only a
comprehension can hold.

`rw_list_append` appends in place and doubles the buffer when full. This is safe
because nothing else can see the list until the comprehension ends.
