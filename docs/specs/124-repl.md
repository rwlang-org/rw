# `rwc repl`

## Context

Trying out one expression takes a file with a `main`, a build, and a run.
[#48](https://github.com/rwlang-org/rw/issues/48) asks for a shell that compiles and runs line
by line, with history, completion, and input of several lines, and that stays alive after an
error.

## Goals

```
$ rwc repl
>>> xs = [3, 1, 2]
>>> def double(n: int) -> int:
...     return n * 2
...
>>> [double(x) for x in xs]
[6, 2, 4]
>>> xs[9]
rw: list_at: index out of bounds
>>> len(xs)
3
```

- Expressions, whose value is printed; statements; and every kind of definition.
- Variables, the heap, tasks, and open connections live on from one input to the next.
- After a compile error, a panic, or Ctrl-C, it goes on with the variables that were there.
- `rwc repl < FILE` does the same without prompts, and exits with 1 if an input failed.

## Non-Goals

- Another language. It is checked and compiled like every program, so a variable has one
  type, and a function cannot use the variables of the statements.
- Debugging, and optimization: the code is compiled with `-O0`.
- Sharing a session, or saving one.

## What can be typed

An input is a line, or several if a bracket, a string, or a block is open. A block ends with
an empty line, as in Python. In a file it ends before the next line that is not indented.

- **Statements** behave as if all of them were in one function. A variable can be declared
  again, with any type: `x: string = "a"` after `x = 1`. An assignment keeps the type.
- **Constants**: `LIMIT: int = 10`, a name in capitals, is a constant, which functions can
  use. Other names with a type are variables.
- **Definitions** replace an earlier one with the same name. The functions that use it are
  compiled with the new one. One that does not fit any more is removed, and so is a variable
  whose class or enum has changed. A note says so.
- **Commands**: `:type EXPR`, `:vars`, `:reset`, `:help`, `:quit`.

`os_exit(n)` leaves the REPL with the status `n`.

## Design

```
rwc repl ──── path of a library ───▶ host (runtime/repl.c and librw.a)
         ◀─── ok, panic, ... ─────── dlopen, call, answer
```

**A library for each input.** The statements become a function `rw__cell`, in a program with
all definitions so far. Its machine code comes from llvmlite, without the functions that it
does not use, and the C compiler only links it. That takes about 0.3 seconds. Compiling with
a JIT in the Python process would be faster, but a crash would end the REPL as well, and the
garbage collector and the fibers would have to share a process with Python.

**Variables** are in slots of the host, which the garbage collector scans. `rw__cell` copies
them to its stack when it starts and back when it ends. So its code is compiled like that of
any function, and an input that panics changes no variable. (What a variable refers to can
change before the panic.)

**Types** are new objects in every analysis. The type of a variable is translated by the name
of its classes and enums, and the variable is only kept if they still have the same fields
and variants. This also covers a module that was edited in between.

**Definitions** are parsed again for every input, and checked as one module that has a file
for each input ([spec 117](117-directory-modules.md)), which gives errors their place, such as
`<input 3>:1:5`.

**Panics.** The functions of the runtime that end the program after a mistake call a hook
first. In the host, it jumps back to the loop that waits for the next input. That works
because statements run on the main thread, which never runs a task. A panic in a task ends
the host, because whoever waits for the task would wait forever. Then the definitions stay,
and the variables are lost. The same goes for a crash.

**Ctrl-C** makes the code jump back at the next safe point ([spec 23](23-preemption.md)), where
no lock of the runtime is held. Code that does not reach one within a second, such as a long
`sleep`, is ended together with the host.

**Completion** asks the language server ([spec 121](121-language-server.md)). The history is in
`~/.cache/rw/repl_history`.
