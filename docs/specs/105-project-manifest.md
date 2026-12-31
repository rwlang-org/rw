# The project manifest, rw.toml

## Context

`import foo` looked only in the entry file's directory and the standard library
(spec 17, spec 54). A library could not live in its own directory, and a
library's tests and examples could not sit in `tests/` and `examples/`, because
they could not import the module above them.

This is the first step toward a package manager
([#57](https://github.com/rwlang-org/rw/issues/57),
[#304](https://github.com/rwlang-org/rw/issues/304)). It works without a network.

```toml
[package]
name = "myapp"
version = "0.1.0"           # optional
rw = ">=0.1.1, <0.3"        # optional: the compilers this package works with

[dependencies]
shapes = { path = "../shapes" }
```

## Goals

- `rw.toml` marks the root of a project. Its modules can be imported from entry
  files in subdirectories.
- Dependencies on other directories, with `path`.
- `build`, `run`, `check`, `test`, `watch`, and the `emit-*` commands follow the
  same rules without new options.
- Without an `rw.toml`, nothing changes.

## Non-Goals

- Fetching packages and a lock file ([#306](https://github.com/rwlang-org/rw/issues/306)).
- A namespace for each package ([#305](https://github.com/rwlang-org/rw/issues/305)):
  module names stay global in a program, so a local `util.rw` is also what a
  dependency's `import util` finds.
- Subdirectories in `import` (`import a.b`) and visibility
  ([#101](https://github.com/rwlang-org/rw/issues/101)).
- `rwc init`, and build options in the manifest.
- Comparing the name of a dependency with the `name` in its own manifest.

## Search order

The project root is the nearest directory with an `rw.toml`, starting at the entry
file's directory and going up. `import foo` then takes the first `foo.rw` in:

1. the entry file's directory
2. the project root
3. the dependencies: those of the root, then theirs, and so on
4. the standard library

The order is the same for every module of the program, as before. A module in the
standard library still imports only from there.

Two dependencies that both have `foo.rw` are an error unless 1 or 2 has it too:
picking one by its position in the manifest would hide a mistake.

Only the directory itself is searched, not its subdirectories.

## The manifest

| Key | Meaning |
|---|---|
| `package.name` | required; letters, digits, `_`, and `-` |
| `package.version` | a string; not used yet |
| `package.rw` | `>=X.Y[.Z]` and `<X.Y[.Z]`, separated by commas. Also checked in dependencies. Skipped when the compiler does not know its version |
| `dependencies.NAME.path` | a directory, relative to this `rw.toml`. It does not need its own `rw.toml`; when it has one, its dependencies are used too |

An unknown key is an error, so that a typing mistake is not silently ignored.
Errors point at the line in `rw.toml`. The TOML parser gives no positions for
keys, so the line is found by searching for the key.

A directory reached twice counts once, which also ends cycles between packages.
Cycles between modules are still an error.

## Changes

- `rwc/manifest.py` (new): reads the manifest and gives the search path.
- `rwc/loader.py`: uses it instead of the entry file's directory.
- `rwc/watch.py`: also watches the root, the dependencies, and the manifests.
  When a manifest is broken, it waits for that file to change.

## Risks

- A forgotten `rw.toml` in a directory far above the program now matters. It only
  adds places to look after the entry file's directory, and an invalid one is
  reported with its path.
- A dependency can hide a standard library module of the same name for the whole
  program. #305 removes this.
- In a source checkout, the compiler's version is the one recorded when it was
  installed. After pulling a release, run `uv sync` again, or `package.rw` is
  compared with the old version.

## Tests

`tests/test_manifest.py`: the search order, dependencies of dependencies, cycles,
each manifest error with its position, the compiler requirement, and the commands.
