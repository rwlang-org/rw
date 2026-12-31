# Labels, notes, and colors in diagnostics

## Context

A diagnostic showed one line of source with a caret
([spec 4](04-diagnostics-and-testing.md)). Many errors are about two places: a name defined
twice, a value that does not fit a declaration further up
([#60](https://github.com/rwlang-org/rw/issues/60)).

```
error: argument 2 of `area`: expected `int`, found `string`
    --> main.rw:4:5
     |
  4  |     geo.area(1, "a")
     |     ^^^^
    ::: geo.rw:1:18
     |
  1  | def area(w: int, h: int) -> int:
     |                  - `h` is declared here
     = help: parse with `str_to_int(...)` (returns `Option[int]`)
```

## Goals

- A diagnostic can have labels, each with a place and a text, also in other files.
- It can have notes: facts that are neither the error nor a way to fix it.
- Colors on a terminal.
- The caret is in the right column after a tab, East Asian text, and combining characters.

## Non-Goals

- Error codes and a page for each.
- A machine-readable format. A language server uses `Diagnostic` itself.
- Exact spans of expressions. The syntax tree has the start of an expression, not its end.

## Format

- The error is marked with `^`, labels with `-` and their text. Lines of one file are in
  order, with `...` between lines that are not next to each other.
- The place of the error comes first after `-->`. Other files follow after `:::`.
- Then come `= note:` lines and the `= help:` line.
- Without labels, the output is what it was before.

Colors are used when standard error is a terminal. Setting `NO_COLOR` to anything, or
`TERM=dumb`, turns them off.

## Where labels are used

| Error | Label |
|---|---|
| a duplicate function, type, alias, trait, or constant | the other definition |
| a local declared twice, or assigned a value of another type | its declaration |
| a returned value of the wrong type | the declared return type |
| a wrong argument, or a wrong number of them | the parameter, or the function |
| a name without `pub` ([spec 117](117-directory-modules.md)) | its definition |

An error in an instance of a generic function has a note with the instance and where it was
needed ([spec 108](108-generic-functions.md)). It was a part of the message.

## Implementation

`DiagnosticRenderer` in `rwc/diagnostics.py` writes a `Diagnostic`. It takes the text of
files that are in memory and reads the others, so `Diagnostic` itself holds only places.

## Verification

`tests/test_render.py` has the layout, the columns, the rules for colors, and the place of
each label above.
