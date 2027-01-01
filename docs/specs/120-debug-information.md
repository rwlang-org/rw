# Debug information

## Context

A debugger saw an rw program as machine code without lines or variables
([#54](https://github.com/rwlang-org/rw/issues/54)).

```
$ rwc build -g app.rw
$ lldb app
(lldb) b app.rw:13
(lldb) run
->  13      q: int = x / by
(lldb) bt
  * frame #0: app`rw_user_half(x=10, by=2) at app.rw:13:14
    frame #1: app`rw_user_work(n=10) at app.rw:23:20
(lldb) p x + 1
(long) 11
```

## Goals

- `rwc build -g` makes an executable in which breakpoints, stepping, backtraces, and
  variables work in lldb and gdb.
- Every instruction has its line, column, and block.

## Non-Goals

- Pretty-printers. A `List` is shown as its `len`, `cap`, and `data`, and the payload of an
  enum and a `Dict` as an address.
- A list of the fibers that wait, and their stacks. A backtrace works in the fiber that runs
  on the current thread.
- Debug information for the runtime: build it with `make -C runtime CFLAGS=-g`.
- `-g` for the other commands, which do not keep the executable.

## Using it

- `-g` makes `-O0` the default. With `-O1` and up, lines are less exact and some variables
  are gone.
- On macOS the information is in `app.dSYM` next to the executable. On Linux it is in the
  executable.
- A function is `half` for `b half`, and `rw_user_half` or `rw_user_geo.half` in a backtrace.
- Expressions have the syntax of C: `p node->name.len`. A record is a pointer to its fields. `Option` has
  `is_some` and `value`, `Result` has `is_ok`, `ok`, and `err`, and a tuple `_0`, `_1`, and
  so on.
- A fiber can go on in another thread after it waits. `next` over an `await` or a `read` can
  then stop late or not at all; set a breakpoint after it.

## Implementation

`rwc/debuginfo.py` makes the LLVM metadata, and the code generator calls it where it enters a
function or a block, emits a statement or an expression, and declares a local. LLVM and clang
make DWARF 4 from it. The offsets of fields are computed from the LLVM types, which all have
their natural alignment.

The language in the metadata is C, because a debugger needs to know one to read expressions.

A location is given to every instruction of a function that has debug information: LLVM
rejects a call without one.

## Verification

`tests/test_debuginfo.py` checks the locals, types, scopes, and files in the metadata, that
LLVM accepts it for several examples, and that the program does the same with it. With gdb
installed it runs a session with a breakpoint in a fiber; on macOS lldb looks up a line.

By hand, the same session ran in lldb on macOS and gdb on Ubuntu 24.04, both on arm64, and
all examples were built with `-g` at `-O0` and `-O2`.
