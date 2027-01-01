# Kernels in rw

Programs that run without an operating system, on the `virt` machine of QEMU (aarch64). `kernel.rw` writes
to the serial port, has its own memory allocator, counts interrupts of the timer, and turns the
machine off.

| File | Contents |
|---|---|
| `kernel.rw` | the kernel |
| `threads.rw` | another kernel, with threads that take turns |
| `machine.rw` | what both need: instructions, the serial port, memory, interrupts, and errors |
| `boot-aarch64.S` | the first instructions, and the table of interrupts |
| `kernel.ld` | where everything goes in memory |

It needs clang, lld, and QEMU (`sudo apt install clang lld qemu-system-arm`, or
`brew install lld qemu`):

```sh
rwc build --freestanding --target aarch64-unknown-none kernel.rw -o kernel.o
clang --target=aarch64-unknown-none -c boot-aarch64.S -o boot.o
ld.lld -T kernel.ld boot.o kernel.o -o kernel.elf
qemu-system-aarch64 -M virt -cpu cortex-a53 -m 128M -nographic -nic none -kernel kernel.elf
```

```
Hello from rw
one
3 ticks of the timer
done
```

With `threads.rw` in place of `kernel.rw`:

```
two busy threads took turns
sum of what two threads sent: 10100
```

Ctrl+A, then X ends QEMU if the kernel does not. What a freestanding program can use is in
[spec 131](../../docs/specs/131-freestanding.md), and how the threads work in
[spec 133](../../docs/specs/133-kernel-threads.md).
