# Programs without an operating system

## Context

Every rw program contains the runtime: the GC, fibers, and I/O, on top of libc and an operating
system. A kernel has none of these. With memory through pointers ([spec 129](129-pointer-memory.md))
and functions that assembly can call ([spec 130](130-export-c.md)), the language has what a small
kernel needs. This is step 5 of [#230](https://github.com/rwlang-org/rw/issues/230), and its example
is step 6.

```sh
rwc build --freestanding --target aarch64-unknown-none kernel.rw -o kernel.o
```

## Goals

- `--freestanding` makes an object file that refers to nothing but what the program declares.
- The subset of the language that works is known, and the rest is an error when compiling.
- An example that boots in QEMU, also in CI.

## Non-Goals

- Linking. The program brings its own linker script, as in
  [`examples/kernel`](https://github.com/rwlang-org/rw/tree/main/examples/kernel).
- Code for the start of the machine and for entering an interrupt, which need a file of assembly.
  Single instructions can be in rw ([spec 132](132-assembly.md)).
- A garbage collector, lists, dicts, strings that are made at run time, and fibers. The runtime
  would have to be split for them.
- Global variables that can change. Use memory at an address of your choice.

## Options

- `--target TRIPLE`, by default `aarch64-unknown-none` or `x86_64-unknown-none`, whichever this
  computer is like. It can be each that the installed clang knows.
- `-O`, `-g`, and `--unchecked` work as usual. `--incremental`, `-l`, and `-L` do not apply.
- Without `-o`, the output is `FILE` with `.o`.

## What is in the object file

The functions that are defined with `extern "c"` are its entry points. Others are only there if an
entry point needs them. `main` has no special meaning, and is not required.

## What works

| Works | Does not |
|---|---|
| integers, `bool`, `tuple`, `Option`, `Result`, enums without data, constants | `float` on most targets, since the kernel would have to save its registers |
| string literals, `len`, `byte_at`, `==` | `+`, f-strings, slices, `str()` |
| `if`, `while`, `for` over `range`, `match`, `defer`, functions, generics, traits | `for` over other things |
| records, enums with data, closures: with `rw_alloc` | `List`, `Dict`, `Bytes` |
| pointers and C functions | `print`, I/O, `spawn`, channels, locks, timers |
| `panic`, `assert`, `unwrap`, checks of divisions | |

Only what the entry points reach counts, so a module can have functions for both worlds. The error
names the function:

```
error: `show` uses strings that are made at run time, which a freestanding program does not have
```

## What the program can provide

| Function | When |
|---|---|
| `extern "c" def rw_alloc(size: usize) -> ptr[u8]` | Needed for records, enums with data, and closures; otherwise the linker reports it as missing. The memory must be zero and aligned to 16 bytes. Nothing frees it |
| `extern "c" def rw_on_panic(text: ptr[u8], size: usize) -> void` | Called with the message of a panic, which includes the place in the source. Without it, or when it returns, the processor gets an invalid instruction |

They can be in another language too. LLVM may also turn loops and copies into calls of `memcpy`,
`memmove`, `memset`, and `memcmp`, which then have to come from somewhere.

## Differences in the code

- There are no safe points ([spec 23](23-preemption.md)), so an endless loop stays one.
- No red zone below the stack pointer, where an interrupt would write.
- Address 0 is memory like any other. Otherwise LLVM removes a function that writes there.
- Only general registers are used on aarch64 and x86_64, and accesses are aligned on aarch64, as
  needed before the MMU is on.

## Implementation

- `rwc/freestanding.py` defines the five functions of the runtime that need no others in LLVM IR,
  looks for references to the rest starting at the entry points, and calls clang.
- Irgen: no safe points, and no C `main`.
- Sema: the two names above may be defined although they start with `rw_`.

## Tests

`tests/test_freestanding.py`: the errors, the symbols in the object files for two processors, and,
if QEMU and lld are there, the example, a panic, and a fault in QEMU. The job `kernel` in CI has them.
