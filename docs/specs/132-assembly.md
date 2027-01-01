# Instructions of the processor: `extern "asm"`

## Context

A kernel waits for interrupts, reads registers of the system, and calls the
firmware. C cannot do that without assembly, and neither could rw: each such
instruction was a function in an assembly file, with a call and a return around
it. This is step 4 of [#230](https://github.com/rwlang-org/rw/issues/230).
Programs with an operating system can use it too, for a counter of cycles or a
system call.

```rw
extern "asm" def timer_frequency() -> usize:
    "mrs {result}, cntfrq_el0"

extern "asm" def firmware(function: u64) -> u64:
    "hvc #0    // {function:x0} {result:x0} {:x1} {:x2} {:x3}"
```

## Goals

- Instructions whose operands are parameters and the result of a function.
- No new syntax: it is an `extern` function with a block.
- Registers that the compiler chooses, so that the function costs nothing when
  it is inlined, and fixed registers for instructions that need them.
- Errors at the line of the source, also those that the assembler finds.

## Non-Goals

- Assembly in the middle of a function. Call a function instead.
- `float` and vectors in registers, and immediate operands.
- More than one result. Write through a pointer.
- Functions without the code that the compiler adds at their start and end,
  such as the entry of an interrupt: these stay in assembly files.
- Choosing between functions for several processors in one program.

## Design

| In the string | Meaning |
|---|---|
| `{name}`, `{result}` | a register that the compiler chooses |
| `{name:x0}` | the parameter or the result in this register; the other uses of it can leave out `:x0` |
| `{:x9}` | the register `x9`, which the instructions change |
| `{{`, `}}` | a brace |

- Each string is a line, or several with `"""`. An instruction that uses a
  register without naming it has the names in a comment, as `hvc` above.
- All parameters must be used, and `{result}` exactly if there is a result.
- The register of a parameter keeps its value, unless it is also that of the
  result or `{:x0}` names it.
- The result never shares a register with a parameter, unless the source says
  so. So an instruction can write it before another reads the parameters.
- Values narrower than a register are extended, by the sign if their type has
  one. On aarch64 a type of up to 32 bits is a `w` register, and an `x`
  register if the source asks for one. On x86_64 the size of the type decides,
  such as `%al` for `u8`.
- The compiler assumes that memory and the flags change, and keeps every call,
  in order. The stack pointer must be the same at the end. On x86_64 a
  program with an operating system must not push either, as the 128 bytes below
  the stack pointer can be in use.
- With `-> Never`, an invalid instruction follows, in case the processor goes on.
- Use numbers as labels (`1:`, `1b`), since an inlined function is there more
  than once.

## Implementation

- `rwc/assembly.py` reads the strings, and makes the function: an `asm
  sideeffect` of LLVM and conversions around it.
- Before the code is generated, clang assembles these functions alone. That
  gives the line of an error, and keeps the REPL alive, since LLVM ends the
  process when it cannot read instructions. It takes one more call of clang,
  only for programs that have such functions. `rwc check` does not do it.

## Tests

`tests/test_assembly.py` runs the same functions on aarch64 and x86_64, at
`-O0`, `-O2`, with `-g`, and in an incremental build, and checks the errors. The
kernels in `examples/kernel` use it.
