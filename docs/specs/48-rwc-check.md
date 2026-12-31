# 48. `rwc check`

Issue: #46

## Motivation

`rwc build` always runs IR generation, LLVM, and a clang link. For editor
integration and quick feedback we want a command that stops after the type
checker.

## Interface

```
rwc check [-q] PATH...
```

- Runs lex → parse → import loading → desugar → sema for each file. No IR is
  generated, nothing is written to disk, and clang is not invoked.
- A directory stands for every `.rw` file under it.
- `main` is not required, so a library can be checked
  ([#307](https://github.com/rwlang-org/rw/issues/307)). When there is one, its
  signature is checked. `build` and `run` still require it.
- Each file that passes prints `FILE: ok` on stdout (suppressed by `-q`).
- Errors are rendered on stderr with the same diagnostic format as
  `rwc build`.
- All files are checked even if an earlier one fails; the exit status is 0
  when every file passes and 1 otherwise.

## Implementation

`driver.check_source(source, filename)` calls `load_program` and
`analyze_program`, converting `LexerError` / `ParserError` into
`CompileError` so the CLI reports every failure the same way.

## Limits

- A syntax error stops the check of that file. Type errors are reported
  together (spec 84).
- Machine-readable output (e.g. JSON for an LSP) is future work.
