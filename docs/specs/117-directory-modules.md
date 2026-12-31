# Modules of several files, and `pub`

## Context

A module was one file, and everything in it was visible to whoever imported it
([#101](https://github.com/rwlang-org/rw/issues/101)). A library that outgrows one file had
to split into modules that expose their internals to each other, and so to everyone.

```rw
# geometry/point.rw
pub class Point:
    x: float
    y: float

# geometry/shape.rw
pub def width(a: Point, b: Point) -> float:
    return distance(a.x, b.x)

def distance(a: float, b: float) -> float:
    return b - a if b > a else a - b

# main.rw
import geometry      # geometry.Point, geometry.width; geometry.distance is an error
```

The issue calls this a package. In rw that is what an `rw.toml` describes
([spec 105](105-project-manifest.md)), so here it is a directory module.

## Goals

- A directory of `.rw` files is one module.
- `pub` says which names other modules can use.
- Errors name the file and line that they are in.

## Non-Goals

- Re-exports (`pub import`). A type alias or a function that calls another does it for one
  name.
- Modules in modules (`import geometry.solid`). A dot names a dependency
  ([spec 106](106-package-namespaces.md)).
- Visibility of fields and methods, and something between `pub` and nothing.
- An entry program of several files that share names. The entry file imports modules.

## Rules

- `import geometry` looks for `geometry.rw` and `geometry/` in each place of the search
  path. Both in one place is an error, so that adding a file never changes what an import
  means.
- The module is every `.rw` file directly in the directory except the test files. A
  directory with an `rw.toml` is another project and is not found.
- The files share one namespace, including their imports. Their order means nothing: a type
  alias can use one from any file. As before, the module must not define `main`.
- `pub` goes before `def`, `extern`, `class`, `enum`, `trait`, `type`, and a constant. An
  `impl` has none: it is there wherever its trait and its type are.
- Only the names with `pub` are visible outside of a directory module. For a module of one
  file this holds when it has at least one `pub`; without any, everything is visible, so
  programs from before `pub` work. The tests in a test file need no `pub`.
- A visible function can take or return a type that is not visible. Others can use such a
  value but not name its type.
- `pub` is not a keyword. `pub: int = 1` is still a constant.

## Implementation

The loader parses each file and joins the lists of definitions into one `Module`. Line `n`
of file `i` becomes `i * 1_000_000 + n`, so positions stay plain numbers in the checker and
the code generator; `LoadedProgram.locate` turns them back when an error, a warning, or the
message of a run-time check is written.

`Module.public` lists the names with `pub`, and `Module.sealed` says that only those are
visible. The checker asks `_require_public` where it looks a name up in an imported module.

`rwc check geometry` and `rwc check geometry/shape.rw` check the module as a whole. Nothing
marks a directory as a module, so they go by what one cannot do without: a definition with
`pub`, no `main`, and no file that imports another one of them. `rwc watch` also watches the
directories next to the files that it watches.

## Verification

`tests/test_directory_module.py` uses every kind of definition with and without `pub`, by
`import` and by `from`, and checks the file and line of errors from the lexer, the parser,
the loader, and the checker, of warnings, and of a run-time check.
`examples/directory_module.rw` is a complete program.
