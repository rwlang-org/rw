# Roadmap

What each milestone of rw means and what it needs. Dates are intentions, not
promises; the issues hold the details.

## Versioning

- **0.x**: a minor release (0.1 → 0.2) may change the syntax, the builtins, or
  the standard library. The [changelog](../CHANGELOG.md) names such changes.
- A patch release (0.1.0 → 0.1.1) is not meant to break programs.
- The runtime's C ABI is internal and may change in any release.

## 0.1: small network programs

The language is complete enough to write a command-line tool or a small
network server without leaving rw, and to install the compiler without
building it.

- [x] Static types with local inference: records with methods, enums, tuples,
  sized integers, `List` / `Dict` / `Option` / `Result`, closures
- [x] Errors as values: `Option`, `Result`, and `?`
- [x] Concurrency: `spawn` / `await`, channels, `select`, locks, cancellation
  and timeouts
- [x] TCP, UDP, and Unix sockets, files, processes, JSON, URLs, templates, logging
- [x] C libraries through `extern "c"`
- [x] `rwc build`, `run`, `check`, `test`, and `watch`, with several errors
  reported at once
- [x] Release binaries for macOS arm64, Linux x86_64, and Linux arm64

Known limits of 0.1:

- No generics or traits in user code; only the built-in containers take type
  parameters.
- `match` is a statement.
- Lists are immutable values: `xs = list_push(xs, v)`.
- No TLS, no Windows, no package manager, and no formatter.

## Next, about 3 months: 0.2

Reusable code, and tools for everyday editing. Required:

- [x] Generic functions ([#105](https://github.com/rwlang-org/rw/issues/105))
- [x] Generic records and enums ([#324](https://github.com/rwlang-org/rw/issues/324))
- [x] A formatter, `rwc fmt` ([#44](https://github.com/rwlang-org/rw/issues/44))
- [x] Libraries from other projects ([#57](https://github.com/rwlang-org/rw/issues/57)):
  - [x] `rw.toml` and `path` dependencies ([#304](https://github.com/rwlang-org/rw/issues/304))
  - [x] A namespace for each package ([#305](https://github.com/rwlang-org/rw/issues/305))
  - [x] Dependencies from git, and a lock file ([#306](https://github.com/rwlang-org/rw/issues/306))

Wanted, but not blocking:

- [x] `match` as an expression ([#13](https://github.com/rwlang-org/rw/issues/13))
- [x] Debug information for lldb / gdb ([#54](https://github.com/rwlang-org/rw/issues/54))
- [x] A step-by-step tutorial ([#65](https://github.com/rwlang-org/rw/issues/65))

## Later, about a year

- [x] Traits ([#104](https://github.com/rwlang-org/rw/issues/104))
- [x] Modules of several files, and `pub` ([#101](https://github.com/rwlang-org/rw/issues/101))
- [x] A language server ([#51](https://github.com/rwlang-org/rw/issues/51))
- [x] TLS ([#235](https://github.com/rwlang-org/rw/issues/235))
- [ ] A playground ([#74](https://github.com/rwlang-org/rw/issues/74)): it works
  ([spec 128](specs/128-playground.md)), but has no public address yet
- [x] A formal grammar ([#64](https://github.com/rwlang-org/rw/issues/64))

## Not planned before 1.0

- WebAssembly: there is a plan ([spec 114](specs/114-wasm-plan.md))
- Windows ([#86](https://github.com/rwlang-org/rw/issues/86))
- Exceptions: errors stay values ([spec 79](specs/79-error-handling.md))
