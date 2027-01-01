# `rwc lint`

## Context

Every build warns about unused variables and matches with missing cases
([spec 73](73-warnings.md)). [#45](https://github.com/rwlang-org/rw/issues/45) asks for a
command that looks for more, with rules that are easy to add.

```
$ rwc lint app.rw
warning[shadowed-name]: `path` shadows the import `path`
    --> app.rw:3:11
     |
  1  | import path
     | - imported here
   ...
  3  | def open_(path: string) -> int:
     |           ^
1 warning
```

## Goals

- `rwc lint PATH...` checks files and directories like `rwc check`, prints the warnings of
  the compiler and what the lint rules find, and exits with 1 if there is anything.
- Rules for unused functions and imports, code that cannot run, and names and assignments
  that are probably not meant.
- A new rule is one function.

## Non-Goals

- Lint rules in `rwc build`. A build should not change its mind about a working program
  when a rule is added.
- Automatic fixes, a configuration file, and comments that turn a rule off for one line.
- Rules from outside of the compiler.

## Rules

| Rule | Finds |
|---|---|
| `unused-variable`, `non-exhaustive-match` | see [spec 73](73-warnings.md) |
| `unused-import` | an import, or a name in `from m import ...`, that nothing in the module uses |
| `unused-function` | a top-level function that cannot be reached |
| `unreachable-code` | the first statement after one that never goes on: `return`, `break`, `continue`, `panic`, `os_exit`, a call of a function of the module that is `-> Never`, `while true:` without `break`, or an `if`, `match`, `select`, or `with` that ends that way in every case |
| `shadowed-name` | a local with the name of a top-level definition or an import, or a local of a closure with the name of one outside |
| `reassigned-variable` | `i = ...` inside the loop over `i`, and `a = ...` for a parameter at the start of the function before anything reads it |

`unused-function` starts from what others can call: `main`, the names with `pub`
([spec 117](117-directory-modules.md)), and the tests of a test file. Methods, constants, and
default values count as used. In a library of one file without `pub` everything is visible,
so the rule finds nothing there. A name that starts with `_` is not reported.

`-W no-RULE` turns a rule off, and `rwc lint --rules` lists them.

## Implementation

`rwc/lint.py` parses the module again and runs the rules on that tree: the checker rewrites
its own. The program is checked first, and with an error the rules do not run, so a rule can
rely on code that compiles. A rule gets the files of one module and yields diagnostics; the
decorator `@rule("name")` adds it, and its docstring is the text for `--rules`.

Uses are found by name, without regard to scopes. A local with the name of an unused function
hides it from `unused-function`, but nothing that is used is ever reported.

## Verification

`tests/test_lint.py` has cases for each rule, with code that must not be reported, and runs
the command on files, directories, and a directory module.
