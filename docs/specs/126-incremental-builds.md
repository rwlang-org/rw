# Incremental builds

## Context

Every build compiled every module of a program, also when one line had changed
([#56](https://github.com/rwlang-org/rw/issues/56)).

```
$ rwc build --incremental app.rw    # compiles all modules
$ vi store.rw                       # change the body of a function
$ rwc build --incremental app.rw    # compiles store.rw only
```

## Goals

- Keep what was compiled of each module, and use it again while nothing that went into it has
  changed.
- After a change that other modules cannot see, neither check nor compile the others.
- The same program, errors, and warnings as with an ordinary build.

## Non-Goals

- Keeping tokens or syntax trees. Every build parses all modules, which is most of the time
  that a build with nothing to compile takes.
- Using old results for a part of a module.
- Sharing the cache between computers.

## Behavior

- `rwc build` and `rwc run` have `--incremental`. `RW_INCREMENTAL=1` turns it on for every
  build, including those of `rwc test`. `rwc watch` always builds this way.
- It is not the default because LLVM then sees one module at a time, and cannot inline a
  function into another module. Generic functions are not affected: see below.
- The results are in `$XDG_CACHE_HOME/rw/build` (default `~/.cache/rw/build`). What no build
  has used for 14 days is deleted. Deleting the directory is always safe.

## What is compiled again

A module is compiled again when one of these has changed:

- its source, or its path;
- the **interface** of a module that it imports, directly or through others;
- the interface of a module with an `impl`, or of one that such a module imports: an impl gives
  a type methods everywhere;
- the compiler, the target, `-O`, `--unchecked`, or `-g`.

The interface of a module is all of it but the bodies of ordinary functions and methods, and
where things are in the file. It includes what is not `pub`, since a generic function may use
that. These do have their bodies in it, with line numbers, because other modules compile their
own copies:

- generic functions, and the methods of generic types;
- methods that a trait has a body for.

## Implementation

`rwc/incremental.py`:

1. Load the program, hash the source and the interface of each module, and make a key from
   what is listed above. The names of the files in the cache are these keys, so nothing in it is
   ever out of date, and going back to an earlier version finds its objects.
2. Run `Sema` with the modules that are in the cache. It collects the declarations of every
   module, as before, but skips the function bodies of those. They had no errors, or they would
   not be there. Their warnings are in the cache and are reported again.
3. For each other module, `IRGen.generate_module` makes an LLVM module with its functions, and
   clang compiles them in parallel. Functions of other modules are declared when they are used.
   An instance of a generic function is emitted in each module that uses it, with internal
   linkage, like the helpers for `==`, `str()`, and `spawn`.
4. Link all objects.

The name of a closure, which is in the message of a panic, now has a number that counts within
the function and not within the program. Otherwise it would change with other modules.

With `-g` on macOS, `rwc` runs `dsymutil` itself, since clang does that only when it compiles and
links in one step.

## Measurements

Seconds, on an Apple silicon Mac with `-O2`. The large program is generated: 41 modules with
26,000 lines.

| Build | Large program | `examples/web_app.rw` |
|---|---|---|
| ordinary | 6.3 | 0.6 |
| incremental, empty cache | 9.0 | 1.8 |
| incremental, function bodies of one module changed | 2.2 | |
| incremental, nothing changed | 0.9 | 0.3 |

The first build is slower because clang starts once for each module.

## Tests

`tests/test_incremental.py` edits a program in many ways and looks at which modules are compiled
and what the program prints. The whole test suite also passes with `RW_INCREMENTAL=1`.
