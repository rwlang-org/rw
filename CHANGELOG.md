# Changelog

## [v0.1.3](https://github.com/rwlang-org/rw/compare/v0.1.2...v0.1.3) - 2027-01-02

- test: make the reader overlap in test_rwlock certain by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/351

## [v0.1.2](https://github.com/rwlang-org/rw/compare/v0.1.1...v0.1.2) - 2027-01-01

- **Types**: generic functions, records and enums, traits, variadic parameters, and `match` as a value.
- **Modules and packages**: `rw.toml`, dependencies from git with `rw.lock`, a namespace for each package, modules of several files, and `pub`.
- **Tools**: `rwc fmt`, `rwc lint`, `rwc doc`, `rwc repl`, `rwc lsp`, incremental builds, debug information for lldb and gdb, and diagnostics with labels and colors.
- **Editors**: a VS Code extension, a tree-sitter grammar, Neovim presets, and an up-to-date Vim syntax file.
- **Library**: TLS for `dial` and `listen`, and the `utf8` module.
- **Low level**: C memory through `ptr[T]`, `extern "c"` functions with a body, `extern "asm"`, and `rwc build --freestanding`, with an example kernel.
- **Installing and documentation**: an install script, a Docker image, and a website with a tutorial, a cookbook, and the complete grammar.

### Changes

- test: fix a port reuse race in test_errors_follow_the_fiber by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/298
- feat: rwc fmt (#44) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/303
- feat: rw.toml and imports from the project root (#304) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/309
- feat: a namespace for each package (#305) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/310
- feat: rwc check for libraries and directories (#307) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/311
- feat: dependencies from git, and rw.lock (#306) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/312
- feat: install script for release builds (#84) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/313
- feat: Docker image, pushed to ghcr.io on release (#83) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/314
- fix: extend narrow results of extern "c" calls; test on Linux arm64 by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/315
- ci: test on Alpine (musl) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/316
- ci: measure coverage and compare it with main by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/317
- ci: benchmarks, compared with the base of each pull request by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/319
- test: property tests for the front end; fix an endless loop and deep nesting by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/318
- docs: the complete grammar, checked against the parser by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/320
- docs: a tutorial in nine lessons by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/321
- docs: a cookbook by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/322
- docs: publish the documentation as a website by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/323
- feat: generic functions (#105) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/325
- feat: traits (#104) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/326
- feat: match as a value (#13, #109) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/327
- feat: utf8 module, and what a character is (#106) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/328
- docs: decide on async functions, sharing, and the wasm plan (#108, #112, #87) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/329
- feat: generic records and enums (#324) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/330
- feat: variadic parameters (#17) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/331
- feat: modules of several files, and pub (#101) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/332
- feat: labels, notes, and colors in diagnostics (#60) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/333
- test: make two tests independent of machine load by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/334
- feat: rwc lint (#45) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/335
- feat: debug information for lldb and gdb (#54) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/336
- feat: a language server, rwc lsp (#51) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/337
- feat: a tree-sitter grammar (#52) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/338
- feat: Neovim presets, and an up-to-date Vim syntax file (#85) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/339
- feat: a VS Code extension (#53) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/340
- feat: rwc repl (#48) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/341
- feat: rwc doc (#50) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/342
- feat: incremental builds (#56) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/343
- feat: TLS for dial and listen (#235) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/344
- feat: a playground that runs on a server (#74) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/345
- feat: read and write C memory through ptr[T] (#230) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/346
- feat: extern "c" functions with a body, for C to call (#230) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/347
- feat: build without an operating system, --freestanding (#230) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/348
- feat: instructions of the processor, extern "asm" (#230) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/349
- feat: threads in the kernel example (#230) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/350

## [v0.1.1](https://github.com/rwlang-org/rw/compare/v0.1.0...v0.1.1) - 2026-12-30

- **Syntax**: expressions over several lines inside brackets, list comprehensions, `in` / `not in`, `if case` / `while case`, unpacking in `for`, f-string format specs, triple-quoted and raw strings, constant expressions, `pass`, and `<<=` / `>>=`.
- **Types**: enums with payloads and nested patterns, structural `==` and printing for compound types, more `Dict` key types, `Bytes` literals and operators, field defaults, static methods, `Never`, and type aliases that can be imported.
- **Loops and concurrency**: `for` over records with a `next` method (such as the lines of a `bufio` reader), `spawn` for any call, and sends and timeouts in `select`.

### Changes

- feat: multi-line expressions inside brackets and trailing commas by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/282
- feat: spawn any function, method, or function value by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/283
- feat: enum payloads and nested patterns by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/284
- rwc: 複合型の構造的な == と print / str() / assert_eq (#266) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/286
- rwc: in / not in 演算子 (#268) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/287
- rwc: Dict のキーに enum・タプル・bool・サイズ付き整数 (#267) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/288
- rwc: for でのアンパックと enumerate / zip / dict_items (#269) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/289
- rwc: f-string の書式指定 {x:.2f} (#271) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/290
- feat: triple-quoted and raw strings, \x and \u escapes (#272) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/291
- feat: Bytes literals, indexing, slicing, + and text (#273) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/292
- feat: panic, -> Never, and while true in the return check (#277) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/293
- feat: if case, while case, unwrap, expect, unwrap_or and map_err (#274) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/294
- feat: constant expressions, and constants of immutable types (#275) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/295
- feat: field defaults, static methods, and methods as values (#276) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/296
- feat: for over records with next (#270) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/297
- feat: import type aliases (#280) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/299
- feat: pass, <<= and >>= (#281) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/300
- feat: list comprehensions (#279) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/301
- feat: sends and timeouts in select (#278) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/302

## [v0.1.0](https://github.com/rwlang-org/rw/compare/v0.0.15...v0.1.0) - 2026-12-27

- The first minor release of rw: a statically typed, Python-flavored language with fibers, channels, and `select`, compiled to native code. The code is the same as v0.0.15.
- 0.1 covers small command-line tools and network servers. The new [roadmap](https://github.com/rwlang-org/rw/blob/main/docs/roadmap.md) lists what is included, the known limits, and what comes next; 0.x minor releases may still break programs.
- Standalone binaries for macOS arm64 and Linux x86_64 / arm64 need only clang and the Boehm GC. The README shows how to start with them.

### Changes

- docs: roadmap, and refresh the README for 0.1 by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/260

## [v0.0.15](https://github.com/rwlang-org/rw/compare/v0.0.14...v0.0.15) - 2026-12-27

- **Language**: enums, sized integers (`i8`–`u64`) with `checked_*` / `saturating_*` arithmetic, the `?` operator for `Option` / `Result`, and C calls through `extern "c"`.
- **Concurrency**: `select` over channels, cooperative `cancel` for futures, and `await_timeout`.
- **Tooling**: type errors are reported together (up to 20), and releases now ship standalone binaries for macOS arm64 and Linux x86_64 / arm64, plus a wheel.

### Changes

- ci: bump Songmu/tagpr from 1.21.2 to 1.22.0 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/246
- ci: bump astral-sh/setup-uv from 10.2.0 to 10.4.2 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/256
- feat: enums without payloads by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/254
- feat: select over channel receives by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/255
- feat: error-handling RFC (Result over exceptions) and the ? operator by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/236
- feat: sized integer types (i8..i64, u8..u64, usize, isize) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/237
- feat: extern "c" declarations and ptr[T] by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/238
- feat: cooperative Future cancellation and await_timeout by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/239
- feat: checked and saturating integer arithmetic; document the overflow policy by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/258
- feat: report several type errors at once by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/259
- ci: build release binaries and the wheel, attach them to the release by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/240

## [v0.0.14](https://github.com/rwlang-org/rw/compare/v0.0.13...v0.0.14) - 2026-11-29

- feat: closures (nested def and lambda, capture by value) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/231
- fix: stdlib json floats, fs/process last_error, stdlib import isolation, leading-zero literals by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/233
- docs: language reference, runtime design, and stdlib reference (en + ja) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/234
- feat: rwc watch rebuilds and reruns on source changes by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/248
- feat: warnings with unused-variable, -W, and --warn-as-error by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/249
- feat: tuple patterns in match by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/250
- feat: -W and --warn-as-error for rwc watch by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/251
- feat: non-exhaustive-match warning for value match by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/252
- feat: RWLock and CondVar by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/253

## [v0.0.13](https://github.com/rwlang-org/rw/compare/v0.0.12...v0.0.13) - 2026-10-12

- feat: garbage collection with the Boehm GC by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/224
- feat: rwc test and assert_eq by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/226
- ci: test Python 3.11, 3.12 and 3.13 by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/227
- feat: UDP (udp:// for dial / listen, recv_from, send_to) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/228
- feat: -O0..-O3 for rwc build / run, -O2 by default by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/229

## [v0.0.12](https://github.com/rwlang-org/rw/compare/v0.0.11...v0.0.12) - 2026-10-12

- ci: bump astral-sh/setup-uv from 10.1.0 to 10.2.0 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/179
- ci: bump Songmu/tagpr from 1.6.1 to 1.21.2 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/180
- feat: json stdlib module, byte_at / chr / str_to_float by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/215
- feat: path and fs stdlib modules by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/216
- feat: log stdlib module; web.rw logs through it by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/217
- feat: process stdlib module (spawn, pipes, wait, kill) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/218
- feat: url module; decoded paths/queries, forms, and cookies in web.rw by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/219
- feat: static files, before/after middleware, and HEAD in web.rw by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/220
- feat: keep-alive and pipelining in web.rw by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/221
- feat: chunked request bodies in web.rw by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/222
- feat: template stdlib module (Mustache subset over json.Value) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/223

## [v0.0.11](https://github.com/rwlang-org/rw/compare/v0.0.10...v0.0.11) - 2026-10-12
- feat: local type inference (x = expr declares x) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/182
- feat: methods on records by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/184
- test: wait for e2e servers to listen instead of a fixed sleep by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/185
- feat: f-strings by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/186
- feat: module constants by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/187
- feat: dict literals by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/188
- feat: tuples and multiple return values by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/189
- feat: match on int / string / bool values by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/190
- feat: sleep, time_ms, and mono_ns by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/191
- feat: OS API (args, environment, cwd, exit) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/192
- feat: default and keyword arguments by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/193
- feat: run-time checks for integer division by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/194
- feat: random numbers by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/195
- fix: loops may reuse an existing variable name by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/196
- feat: channels (Channel[T]) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/197
- feat: await_all and await_any by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/198
- feat: fiber-aware Mutex by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/199
- fix(runtime): await_any returns the first future to finish by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/200
- feat: with and defer by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/201
- feat: rwc check (type-check without codegen) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/202
- feat: did-you-mean suggestions and conversion hints by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/203
- feat: dial / listen / accept / open with address strings (RFC #175) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/204
- feat: last_error / error_name / error_message for I/O builtins by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/205
- feat: write_all builtin by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/206
- feat: read / write / accept / connect timeouts by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/207
- feat: stdlib search path and bufio.Reader by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/208
- feat: str_lstrip / str_rstrip / str_rfind by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/209
- feat: shutdown / set_nodelay / set_keepalive / set_backlog by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/210
- test: run e2e servers on port 0 and read the announced address by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/211
- test: eight fibers accepting on one listener by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/212
- feat: signal_wait, close wakes parked fibers, graceful web shutdown by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/213

## [v0.0.10](https://github.com/rwlang-org/rw/compare/v0.0.9...v0.0.10) - 2026-10-12
- feat: int()/float()/str() conversions and string ordering by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/170
- feat: compound assignment (+= and friends) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/171
- feat: string builtins (split, join, strip, replace, lower, upper, contains, ends_with) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/173
- fix: continue in a range-for no longer loops forever by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/174
- fix(irgen): allocate locals in the entry block (loops overflowed fiber stacks) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/176
- feat: list literals, indexing, slicing, and for-each by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/177
- feat: generic Option[T] and Result[T, E] by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/178
- feat: Dict[K, V] by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/181

## [v0.0.9](https://github.com/rwlang-org/rw/compare/v0.0.8...v0.0.9) - 2026-10-11
- feat: preempt long-running fibers at safe points by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/155
- fix(runtime): make parked fibers wakeable only after their context is saved by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/157
- feat(runtime): offload blocking fds (stdin, pipes) to the aio pool by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/158

## [v0.0.8](https://github.com/rwlang-org/rw/compare/v0.0.7...v0.0.8) - 2026-10-11
- feat: string search and conversion builtins + HTTP hello server by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/147
- fix(runtime): detach fire-and-forget fibers and free handles safely by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/149
- feat: records (class with fields) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/150
- feat: import records from other modules by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/151
- feat: function values (Callable[[...], R]) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/152
- feat: List[T] for any element type by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/153
- feat: a web application framework written in rw by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/154

## [v0.0.7](https://github.com/rwlang-org/rw/compare/v0.0.6...v0.0.7) - 2026-10-11
- ci: bump actions/checkout from 4.2.2 to 7.0.1 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/140
- ci: bump astral-sh/setup-uv from 6.1.0 to 10.1.0 by @dependabot[bot] in https://github.com/rwlang-org/rw/pull/143
- docs: translate all Japanese docs to English by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/136
- feat: namespaced import (PR1: plain import + qualified calls) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/133
- feat: from import (PR2: from x import y [as w]) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/134
- feat: import as (PR3: import x as m) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/135

## [v0.0.6](https://github.com/rwlang-org/rw/compare/v0.0.5...v0.0.6) - 2026-10-11

- ci: add lint/format checks with ruff/black/mypy (#76) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/124
- chore: add pre-commit-hooks configuration (#88) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/125
- docs: add CONTRIBUTING.md (#70) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/126
- docs: add Issue / PR templates (#72) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/127
- ci: SHA-pin GitHub Actions and add dependabot (#81) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/128
- docs: add CoC / SECURITY / LICENSE (#71) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/129
- ci: fix tagpr action SHA pin by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/144

## [v0.0.5](https://github.com/rwlang-org/rw/compare/v0.0.4...v0.0.5) - 2026-06-06

- examples: add a TCP chat server sample by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/113
- lang: implement the ternary / conditional expression (x if cond else y) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/114
- docs: add the language spec for the conditional (ternary) expression by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/115
- stdlib: file I/O and generic fd read/write/close (#33) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/116
- runtime: make file I/O asynchronous (offload to a thread pool) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/117
- lang: extend numeric literals (hex, octal, binary, exponent, underscore separators) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/118
- lang: implement bitwise operators (& | ^ ~ << >>) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/119
- lang: implement break / continue statements (targeting while loops) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/120
- lang: implement the assert statement by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/121
- lang: implement type aliases (type Foo = ...) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/122
- stdlib: implement math built-in functions (LLVM intrinsics) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/123

## [v0.0.4](https://github.com/rwlang-org/rw/compare/v0.0.3...v0.0.4) - 2026-05-23
- rwc + runtime: netpoller + minimal TCP API (echo server) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/97

## [v0.0.3](https://github.com/rwlang-org/rw/compare/v0.0.2...v0.0.3) - 2026-05-23
- rwc: minimal string extensions (len, ==, +) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/91
- rwc: Bytes type (immutable, minimal echo set) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/92
- rwc: List[int] type (immutable, monomorphic, minimal echo set) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/93
- rwc: Option[int] type and minimal match syntax (Python 3.10 style) by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/94
- rwc: Result[int, int] type and Ok/Err arm extension for match by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/95

## [v0.0.2](https://github.com/rwlang-org/rw/compare/v0.0.1...v0.0.2) - 2026-05-20
- evolve the runtime into a Go-style M:N scheduler by @ryuichi1208 in https://github.com/rwlang-org/rw/pull/90

## [v0.0.1](https://github.com/ryuichi1208/rw/commits/v0.0.1) - 2026-05-17
- rw v0.0.1: MVP compiler with fiber-backed runtime by @ryuichi1208 in https://github.com/ryuichi1208/rw/pull/1
- ci: automate releases with tagpr by @ryuichi1208 in https://github.com/ryuichi1208/rw/pull/2
- fix(ci): pass GITHUB_TOKEN to tagpr by @ryuichi1208 in https://github.com/ryuichi1208/rw/pull/3
