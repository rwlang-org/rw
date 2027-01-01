# Functions that C can call

## Context

`extern "c"` calls C from rw ([spec 81](81-extern-c.md)), but nothing outside rw could call an rw
function. C libraries call back into the program, and a program without an operating system is
called by the processor and by assembly: at the start, and for each interrupt. This is a part of
step 1 of [#230](https://github.com/rwlang-org/rw/issues/230) that was left, and needed for step 5.

```rw
extern "c" def on_line(text: ptr[u8], count: ptr[i32]) -> void:
    print(str_from_cstr(text))
    ptr_store(count, ptr_load(count) + 1)

extern "c" def read_lines(file: ptr[u8]) -> i32     # in C; calls on_line(const char *, int32_t *)
```

## Goals

- `extern "c" def` with a body defines a function with the symbol and the calling convention of C.
- rw can call it as any other function.

## Non-Goals

- Pointers to functions, as `qsort` takes them.
- Calls from threads that C has started.
- Header files for C.

## Rules

- `as "symbol"` gives it another name in C, as in a declaration.
- Parameters and the result have the types that can be passed to C, and no default values, type
  parameters, or `*`.
- A symbol can be defined once in a program. Declarations of it in other modules have to agree with
  it. Names that start with `rw_`, and `main`, stay reserved.
- It can do all that other functions can, also wait: the C function that called it then waits too.
  When it runs on a fiber, both use the 64 KiB stack of that fiber.
- C must call it on a thread that runs rw, so while rw is calling C. On another thread, the GC does
  not know the stack, and the program may crash.
- A panic ends the program without returning to C.

## Implementation

- Parser: `FuncDef.exported`. The grammars for tree-sitter and in [spec 02](02-syntax-and-types.md)
  have the optional body.
- Sema: bodies are checked as usual, and two definitions of one symbol are an error.
- Irgen: the function gets the C symbol. Results narrower than 32 bits are extended by it, since
  some ABIs let a caller rely on that.

## Tests

`tests/test_cli_link.py` has a C library that calls rw, which changes fibers in between, at `-O0`,
`-O2`, and with `--incremental`.
