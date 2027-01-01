// The `virt` machine of QEMU enters here, with the other processors asleep.
.section .text.boot, "ax"
.global _start
_start:
    ldr x0, =stack_top
    mov sp, x0
    // No .bss is cleared: QEMU gives zeroed memory.
    ldr x0, =vectors
    msr vbar_el1, x0
    isb
    bl kernel_main
halt:
    wfi
    b halt

// Of the 16 entries, the one for an interrupt in the kernel is used.
.balign 2048
vectors:
.rept 5
    b unexpected
    .balign 128
.endr
    b on_irq
    .balign 128
.rept 10
    b unexpected
    .balign 128
.endr

unexpected:
    mrs x0, esr_el1
    mrs x1, elr_el1
    bl on_fault
    b halt

// All registers go to the stack of what was interrupted. The handler gets this
// place, and returns the one to go on from, which can be another thread's.
on_irq:
    sub sp, sp, #272
    stp x0, x1, [sp, #0]
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    stp x6, x7, [sp, #48]
    stp x8, x9, [sp, #64]
    stp x10, x11, [sp, #80]
    stp x12, x13, [sp, #96]
    stp x14, x15, [sp, #112]
    stp x16, x17, [sp, #128]
    stp x18, x19, [sp, #144]
    stp x20, x21, [sp, #160]
    stp x22, x23, [sp, #176]
    stp x24, x25, [sp, #192]
    stp x26, x27, [sp, #208]
    stp x28, x29, [sp, #224]
    mrs x0, elr_el1
    mrs x1, spsr_el1
    stp x30, x0, [sp, #240]
    str x1, [sp, #256]
    mov x0, sp
    bl on_interrupt
    mov sp, x0
    ldp x30, x0, [sp, #240]
    ldr x1, [sp, #256]
    msr elr_el1, x0
    msr spsr_el1, x1
    ldp x0, x1, [sp, #0]
    ldp x2, x3, [sp, #16]
    ldp x4, x5, [sp, #32]
    ldp x6, x7, [sp, #48]
    ldp x8, x9, [sp, #64]
    ldp x10, x11, [sp, #80]
    ldp x12, x13, [sp, #96]
    ldp x14, x15, [sp, #112]
    ldp x16, x17, [sp, #128]
    ldp x18, x19, [sp, #144]
    ldp x20, x21, [sp, #160]
    ldp x22, x23, [sp, #176]
    ldp x24, x25, [sp, #192]
    ldp x26, x27, [sp, #208]
    ldp x28, x29, [sp, #224]
    add sp, sp, #272
    eret

.section .bss
.balign 16
    .space 65536
stack_top:
