# WebAssembly: how fibers could work

## Context

[#87](https://github.com/rwlang-org/rw/issues/87) asked for two more targets. Linux arm64
is built and tested in CI. For WebAssembly it asked for a plan, because the runtime
depends on things that WebAssembly does not have. This is that plan, as of the end of
2026. Nothing is implemented.

## What the runtime needs

| Part | Today | In WebAssembly |
|---|---|---|
| Switching fibers | Assembly that saves registers and changes `sp`; stacks from `mmap` | Code cannot reach the call stack or the registers |
| Garbage collection | Boehm GC scans stacks and registers for pointers | Locals are not in memory, so it does not see them |
| Workers | One pthread per CPU | Threads are optional, and need shared memory |
| I/O | kqueue / epoll, sockets, a thread pool | WASI: files, `poll_oneoff`, sockets in newer versions. Browsers: only through JavaScript |
| Pointers | 64 bits; `rwc/irgen.py` and `runtime.h` assume it in places | 32 bits, unless memory64 is used |

## Ways to switch fibers

| | Asyncify | JSPI | Stack switching |
|---|---|---|---|
| What it is | A Binaryen pass that rewrites functions, so that they can save their locals and return, and later continue | The engine suspends WebAssembly when JavaScript returns a promise | Instructions for continuations in WebAssembly itself |
| Runs on | Every engine | Browsers (standardized, phase 5); not in WASI | Experimental: phase 3 of the standard, behind a flag in Wasmtime |
| Cost | Larger and slower code in every function that can wait. In rw that is nearly all of them (spec 112) | None in the code | None in the code |
| Fits fibers | Yes | Yes, but every switch goes through JavaScript | Yes, it is made for this |

## Decision

1. **Not before 1.0**, and no half-working target in the meantime.
2. **Start with Asyncify and one worker.** It is the only way that works in WASI and in
   browsers today. With one worker, the scheduler (spec 06) needs no threads: an idle
   worker polls instead of sleeping.
3. **Keep the switch behind the existing interface.** `runtime/fiber` has one function
   per architecture that switches contexts. WebAssembly gets another one, so stack
   switching can replace Asyncify later without changes elsewhere.
4. **Keep Boehm GC**, and collect only when all locals are in memory. Binaryen's
   `--spill-pointers` writes them there. It has to run before Asyncify in the same
   `wasm-opt` call.

The largest risk is step 4. The spill pass is known to miss some pointers, which
means memory freed while in use
([binaryen#9307](https://github.com/WebAssembly/binaryen/issues/9307)). A safer way is to
collect only when no fiber is running: Asyncify has then written the locals of all
fibers to memory. A program that allocates a lot without ever waiting would need a safe
point (spec 23) that gives it the chance.

## Order of work

Each step is useful alone, and shows whether the next one is worth it.

1. 32-bit pointers: take sizes from the target's data layout instead of assuming 8 bytes.
   This can be tested without WebAssembly.
2. `rwc build --target wasm32-wasi` for programs without fibers: arithmetic, strings,
   lists, and files. `spawn` is a compile error. The heap only grows.
3. The collector, with a test that allocates under pressure.
4. Fibers through Asyncify, timers, and channels. Measure size and speed.
5. Browsers: `print`, and `fetch` behind the I/O interface.

A playground ([#74](https://github.com/rwlang-org/rw/issues/74)) does not need this: it
can compile and run programs on a server.

## Sources

- [Stack switching](https://github.com/WebAssembly/stack-switching) and the
  [status of proposals](https://github.com/WebAssembly/proposals)
- [JSPI](https://github.com/WebAssembly/js-promise-integration)
- [Asyncify](https://emscripten.org/docs/porting/asyncify.html)
- [Conservative collection in Emscripten](https://github.com/emscripten-core/emscripten/issues/18251)
