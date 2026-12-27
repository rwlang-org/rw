# 84. Reporting several errors at once

Issue: #58

## Context

The type checker raised a `CompileError` at the first problem, so fixing a
file with five mistakes took five compiler runs.

## Goals

- The type checker continues after an error and reports all of them
- One mistake gives one diagnostic: no follow-up errors
- A limit on the number of errors

## Behaviour

```
error: undefined function: lenght
    --> a.rw:2:9
     |
  2  |     n = lenght(s)
     |         ^^^^^^
error: return type mismatch: expected `int`, found `string`
    --> a.rw:4:5
     |
  4  |     return s
     |     ^^^^^^
2 errors
```

- Errors come in the order they are found. With a single error the output is
  the same as before, with no count.
- After 20 errors the checker stops and prints
  `too many errors; stopped after 20`.
- Lexer, parser, and import errors still stop at the first one.

## Recovery

Checking proceeds in phases: type names, imports, aliases, fields and methods,
constants, function signatures, and function bodies. Within a phase, an error
in one declaration does not affect the next one. **A phase with errors is the
last one**, since later phases would mostly report its consequences. (A missing
or wrong `main` does not stop the bodies from being checked, and a bad
`from m import x` only skips the bodies of that module.)

In a function body, the unit of recovery is the statement:

- The rest of a statement after its first error is skipped, and checking goes on
  with the next statement.
- If the error is in the header of an `if`, `while`, `for`, `with`, or an
  `Option` / `Result` `match`, its blocks are still checked.
- A variable whose declaration failed takes its declared type if there is one.
  Otherwise it has the internal type `T.ERROR`.

## Suppressing follow-up errors

An error is dropped if

- its message mentions `T.ERROR`, whose name cannot occur in a program,
- the statement, not counting nested blocks, uses a variable whose type
  involves `T.ERROR`, or
- the same diagnostic was already reported.

"Does not return on all paths" is not reported for a block in which a
statement failed.

This can hide a real error in a statement that also uses a broken variable. It
appears once the first one is fixed.

## Implementation

- `CompileError.diagnostics` holds all of them; `.diagnostic` is still the
  first, and `.truncated` tells whether the limit was hit.
- sema: `_check_block` catches errors per statement, `_recover_from` declares
  the names and checks the blocks, `_recovering()` guards one declaration, and
  `_end_phase()` ends the analysis when a phase had errors. The code that
  raises errors did not change.

## Non-Goals

- Recovery in the parser
- Several errors within one expression
