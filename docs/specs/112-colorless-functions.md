# Functions have no color

## Context

Whether a function that waits should be marked (`async def`), and which functions
`spawn` accepts, was open ([#108](https://github.com/rwlang-org/rw/issues/108)). This
spec decides the first; spec 86 has settled the second.

## Decision

rw has one kind of function. There is no `async`, no effect in a function's type, and no
warning about where `await` is used.

| Question | Answer |
|---|---|
| What can be spawned? | A function, a method, or a function value (spec 86). Not builtins or constructors |
| Where can `await` be used? | Everywhere, also in `main` |
| What does a wait stop? | In a fiber, only that fiber. In `main`, the main thread; fibers go on |
| How does a reader see that a call may wait? | From its documentation, not from its type |

- **The mark would carry no information the compiler needs.** Languages mark such
  functions because waiting needs a different calling convention there. An rw fiber has
  its own stack (spec 05), so any function can wait at any depth.
- **It would split the libraries.** With a mark, `bufio`, `json`, and every function that
  takes a callback would exist twice, or all functions would end up marked.
- **No warning for `await` outside a fiber.** The issue suggested one. `main` is not a
  fiber, and starting work and awaiting it there is the usual shape of a program.
- **No `is_async` attribute kept in reserve.** It would have to be right for calls
  through function values and traits, and nothing would use it.

## What this asks of a program

The compiler does not point out a call that waits. Two rules follow:

- Do not hold a `Mutex` across a call that can wait for long: I/O, `await`, a channel.
  Other fibers that want the lock wait as well.
- A value shared between fibers may change during any call, and, since fibers run in
  parallel, also between two statements. Spec 113 says what is shared.

## What blocks a worker

A wait in the runtime (I/O, `sleep`, `await`, channels, locks) parks the fiber, and its
worker runs others. A long computation is preempted at the next safe point (spec 23).
Two cases do keep a worker busy:

- a C function called through `extern "c"`, until it returns;
- one long runtime call, such as `str_join` of a huge list.

If C calls that block turn out to be common, the answer is a way to run a call on the
pool that already serves regular files (spec 25). It is not a color.

## Non-Goals

- An effect system.
- Spawning builtins: wrap the call in a `lambda` or a `def`.

This spec changes no code.
