# Threads in a kernel: an example

## Context

The last step of [#230](https://github.com/rwlang-org/rw/issues/230) is to use
what the scheduler of rw taught ([specs 05](05-fibers.md),
[06](06-scheduler-mn.md), [23](23-preemption.md), and
[24](24-park-after-save.md)) in a kernel. `examples/kernel/threads.rw` does so,
with the instructions of [spec 132](132-assembly.md).

## Goals

- Threads that the timer interrupts, so that one in an endless loop does not
  stop the others.
- Waiting and waking without losing a wake-up, shown by a queue between threads.
- Everything but the entry of the interrupt in rw.

## Non-Goals

- `spawn`, `await`, and channels in freestanding programs. They need the GC and
  the runtime.
- Several processors, priorities, memory protection, and programs in user mode.
- Floating point registers, which freestanding code does not use on aarch64.

## Design

| Runtime of rw | This kernel |
|---|---|
| A fiber stops at safe points, where a flag asks it to ([spec 23](23-preemption.md)) | The timer interrupts it at any instruction |
| A switch saves the registers that a call must keep | The interrupt saves all of them, on the stack of the thread |
| After the switch, the scheduler makes a parked fiber known to those who can wake it, so nobody runs it before it is saved ([spec 24](24-park-after-save.md)) | A switch happens only in the interrupt, where no other can come, after the registers are saved |
| `park` and `unpark` | `park` and `wake` |
| A queue for each worker, and stealing | One table, in turn |

- `on_irq` in the assembly file saves the registers and calls `on_interrupt`
  with their place. The result is the place of the registers to go on with.
  This is the only way a thread stops or goes on.
- A new thread is a stack with registers as if it had been interrupted at its
  first instruction.
- To give up its turn, a thread raises an interrupt by software.
- `park` is called with interrupts disabled, after the thread has looked at what
  it waits for. It marks the thread as waiting, enables interrupts, and raises
  one. Another thread can wake it in between. It is then ready before it has
  stopped, and simply goes on.
- A thread that was woken looks again, as another may have been faster.
- Thread 0 is the kernel. It sleeps until the next interrupt when its turn
  comes, and is always ready, so the search for the next thread ends.

## Tests

`tests/test_freestanding.py` starts it in QEMU several times. Two threads each
wait in a loop for a sign of the other, which only ends if the timer switches
them. Two others send 200 numbers to a fifth through a queue with one place, so
each waits often.
