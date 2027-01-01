# A kernel in rw

A program that runs without an operating system, on the `virt` machine of QEMU (aarch64). It writes
to the serial port, has its own memory allocator, counts interrupts of the timer, and turns the
machine off.

| File | Contents |
|---|---|
| `kernel.rw` | the kernel |
| `boot-aarch64.S` | the first instructions, the table of interrupts, and instructions that rw does not have |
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

Ctrl+A, then X ends QEMU if the kernel does not. What a freestanding program can use is in
[spec 131](../../docs/specs/131-freestanding.md).
