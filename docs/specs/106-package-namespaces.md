# A namespace for each package

## Context

Module names were global in a program. Two libraries with an internal `util.rw`
could not be used together, and a program with its own `json.rw` broke every
library that imported the standard one
([#305](https://github.com/rwlang-org/rw/issues/305)). With dependencies
(spec 105), this would happen to people who wrote neither file.

A **package** is a project with its `rw.toml`, a dependency, or the standard
library. A program without an `rw.toml` is one package.

```rw
import geo                      # my own geo.rw, or the standard library's
import shapes.geo as sg         # geo.rw of the dependency `shapes`
from shapes.geo import area
```

## Goals

- A module is identified by its file, not by its name.
- Imports are resolved in the package of the file that contains them. Nothing in
  the program that uses a library changes what the library imports.
- `import dep.module` names a module of a dependency.
- Types and errors tell modules with the same name apart.

## Non-Goals

- Subdirectories as packages, and visibility
  ([#101](https://github.com/rwlang-org/rw/issues/101)). Every module of a
  dependency can be imported.
- More than one dot in an import.
- Two versions of one dependency. Packages are told apart by directory, so it
  would work, but nothing chooses versions yet
  ([#306](https://github.com/rwlang-org/rw/issues/306)).

## Rules

| Import | Looks in |
|---|---|
| `import foo`, in a project | the entry file's directory, the project root, the standard library |
| `import foo`, in a dependency | the dependency's directory, the standard library |
| `import foo`, in the standard library | the standard library |
| `import dep.foo` | the directory of `dep` in the `[dependencies]` of this package |

This replaces the search order of spec 105, where `import foo` also looked in the
dependencies and their order decided. That version was never released.

- `import dep.foo` makes the module available as `foo`; `as` gives another name.
- A package can only import from its own dependencies, not from theirs.
- `import foo` for a module that only a dependency has is an error that shows the
  right import.
- Names in `[dependencies]` must be identifiers, so no `-`. A `package.name` may
  still have one.

## Implementation

The loader keeps a map from file to **key**. The key is the module's name, or
`<package>/<name>` when another file has that name already, and it replaces
`Import.module`. `Import.name` keeps the name as written, for the qualifier.
The later stages used the module name as an opaque key and did not change: the key
is part of function keys, type identity, and LLVM symbols, and `/` cannot be part
of an rw name.

An error about two types of the same name shows both keys, for example
`util.Value` and `b/util.Value`.

## Tests

`tests/test_manifest.py`: three packages with the same module and type names in
one program, dependencies of dependencies, cycles across packages, and the errors.
`tests/test_loader.py`: a local `json.rw` next to the standard one.
