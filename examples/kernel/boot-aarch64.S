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

// What a function of C may change is saved around the handler.
on_irq:
    sub sp, sp, #176
    stp x0, x1, [sp]
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    stp x6, x7, [sp, #48]
    stp x8, x9, [sp, #64]
    stp x10, x11, [sp, #80]
    stp x12, x13, [sp, #96]
    stp x14, x15, [sp, #112]
    stp x16, x17, [sp, #128]
    stp x18, x30, [sp, #144]
    bl on_interrupt
    ldp x0, x1, [sp]
    ldp x2, x3, [sp, #16]
    ldp x4, x5, [sp, #32]
    ldp x6, x7, [sp, #48]
    ldp x8, x9, [sp, #64]
    ldp x10, x11, [sp, #80]
    ldp x12, x13, [sp, #96]
    ldp x14, x15, [sp, #112]
    ldp x16, x17, [sp, #128]
    ldp x18, x30, [sp, #144]
    add sp, sp, #176
    eret

// The instructions that the kernel needs, as functions.
.global wait_for_interrupt
wait_for_interrupt:
    wfi
    ret

.global enable_interrupts
enable_interrupts:
    msr daifclr, #2
    ret

.global timer_frequency
timer_frequency:
    mrs x0, cntfrq_el0
    ret

// The timer interrupts once, after x0 ticks.
.global timer_start
timer_start:
    msr cntv_tval_el0, x0
    mov x0, #1
    msr cntv_ctl_el0, x0
    ret

// PSCI SYSTEM_OFF: ends QEMU.
.global power_off
power_off:
    ldr x0, =0x84000008
    hvc #0
    b halt

.section .bss
.balign 16
    .space 65536
stack_top:
