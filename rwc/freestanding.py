"""Programs without an operating system (spec 131): `rwc build --freestanding`
makes an object file that needs neither the runtime nor a C library."""

from __future__ import annotations

import platform
import re
import subprocess
import tempfile
from pathlib import Path

from llvmlite import ir

from .diagnostics import CompileError, Diagnostic
from .sema import FREESTANDING_HOOKS

I1, I8, I32, I64 = (ir.IntType(n) for n in (1, 8, 32, 64))
I8P = I8.as_pointer()

# What a function of the runtime is for, by how its name starts.
_FEATURES = {
    "rw_print": "print", "rw_list": "lists", "rw_dict": "dicts", "rw_chan": "channels", "rw_select": "select",
    "rw_spawn": "fibers", "rw_await": "fibers", "rw_detach": "fibers", "rw_sleep": "timers", "rw_mutex": "locks",
    "rw_rwlock": "locks", "rw_cond": "locks", "rw_str": "strings that are made at run time",
    "rw_cstr": "strings that are made at run time", "rw_chr": "strings that are made at run time",
    "rw_bytes": "Bytes that are made at run time",
}


def _define(mod: ir.Module, name: str) -> tuple[ir.Function, ir.IRBuilder]:
    fn = mod.globals[name]
    fn.linkage = "internal"
    return fn, ir.IRBuilder(fn.append_basic_block("entry"))


def _hook(mod: ir.Module, name: str, fty: ir.FunctionType) -> ir.Function:
    """A function that the program gives, in rw or in another language."""
    fn = mod.globals.get(name)
    return fn if fn is not None else ir.Function(mod, fty, name)


def add_support(mod: ir.Module) -> None:
    """Define the few functions of the runtime that need nothing else."""
    void = ir.VoidType()
    zero, one = ir.Constant(I64, 0), ir.Constant(I64, 1)

    fn, b = _define(mod, "rw_str_len")
    b.ret(b.extract_value(fn.args[0], 0))

    fn, b = _define(mod, "rw_byte_at")
    text, i = fn.args
    inside, outside = fn.append_basic_block("inside"), fn.append_basic_block("outside")
    b.cbranch(b.icmp_unsigned("<", i, b.extract_value(text, 0)), inside, outside)
    b.position_at_end(inside)
    b.ret(b.zext(b.load(b.gep(b.extract_value(text, 1), [i])), I64))
    b.position_at_end(outside)
    b.ret(ir.Constant(I64, -1))

    fn, b = _define(mod, "rw_str_eq")
    entry, loop, more = b.block, fn.append_basic_block("loop"), fn.append_basic_block("more")
    same, different = fn.append_basic_block("same"), fn.append_basic_block("different")
    size = b.extract_value(fn.args[0], 0)
    left, right = (b.extract_value(a, 1) for a in fn.args)
    b.cbranch(b.icmp_unsigned("==", size, b.extract_value(fn.args[1], 0)), loop, different)
    b.position_at_end(loop)
    at = b.phi(I64)
    b.cbranch(b.icmp_unsigned("==", at, size), same, more)
    b.position_at_end(more)
    after = b.add(at, one)
    b.cbranch(b.icmp_unsigned("==", b.load(b.gep(left, [at])), b.load(b.gep(right, [at]))), loop, different)
    at.add_incoming(zero, entry)
    at.add_incoming(after, more)
    b.position_at_end(same)
    b.ret(ir.Constant(I8, 1))
    b.position_at_end(different)
    b.ret(ir.Constant(I8, 0))

    alloc = _hook(mod, "rw_alloc", ir.FunctionType(I8P, [I64]))
    fn, b = _define(mod, "rw_gc_alloc")
    b.ret(b.call(alloc, [fn.args[0]]))

    fn, b = _define(mod, "rw_gc_free")
    b.ret_void()

    trap = mod.declare_intrinsic("llvm.trap", (), ir.FunctionType(void, []))
    on_panic = _hook(mod, "rw_on_panic", ir.FunctionType(void, [I8P, I64]))
    if on_panic.is_declaration:
        on_panic.linkage = "weak"   # another object file may have a better one
        b = ir.IRBuilder(on_panic.append_basic_block("entry"))
        b.call(trap, [])
        b.unreachable()
    for name in ("rw_panic", "rw_panic_at"):
        fn, b = _define(mod, name)
        fn.attributes.add("cold")
        b.call(on_panic, [b.extract_value(fn.args[0], 1), b.extract_value(fn.args[0], 0)])
        b.call(trap, [])
        b.unreachable()


def check_references(mod: ir.Module, places: dict[str, tuple[str, str, int, int]]) -> None:
    """Report what the exported functions need that only the runtime has, and
    remove what they do not need, which could refer to the runtime too.
    `places` has the name, file, line, and column of each function."""
    bodies = {name: value for name, value in mod.globals.items()
              if (not value.is_declaration if isinstance(value, ir.Function) else value.initializer is not None)}
    todo = [name for name, value in bodies.items() if isinstance(value, ir.Function) and value.linkage != "internal"]
    owner = {name: name for name in todo}
    missing: dict[tuple[str, str], None] = {}
    while todo:
        name = todo.pop()
        for quoted, plain in re.findall(r'@(?:"([^"]*)"|([\w.$-]+))', str(bodies[name])):
            used = quoted or plain
            if used in bodies and used not in owner:
                # A helper is reported as the function that needs it.
                owner[used] = used if used in places else owner[name]
                todo.append(used)
            elif used.startswith("rw_") and used not in bodies and used not in FREESTANDING_HOOKS:
                missing[owner[name], used] = None
    errors = []
    seen = set()
    for where, used in missing:
        feature = next((text for start, text in _FEATURES.items() if used.startswith(start)),
                       f"`{used.removeprefix('rw_')}`")
        name, file, line, col = places.get(where, (where, mod.name, 1, 1))
        if (where, feature) not in seen:
            seen.add((where, feature))
            errors.append(Diagnostic(file, line, col, len(name),
                                     f"`{name}` uses {feature}, which a freestanding program does not have"))
    if errors:
        raise CompileError(*sorted(errors, key=lambda d: (d.file, d.line)))
    for name in bodies.keys() - owner.keys():
        del mod.globals[name]


def default_target() -> str:
    arch = {"arm64": "aarch64", "AMD64": "x86_64"}.get(platform.machine(), platform.machine())
    return f"{arch}-unknown-none"


def _machine_flags(target: str) -> list[str]:
    arch = target.split("-")[0]
    if arch in ("aarch64", "arm64"):
        # Before the MMU is on, memory allows aligned accesses only.
        # Floating point registers are off at first, and not saved for interrupts.
        return ["-mstrict-align", "-mgeneral-regs-only"]
    if arch == "x86_64":
        return ["-mno-mmx", "-mno-sse", "-mno-sse2"]   # not saved for interrupts
    if arch.startswith("riscv"):
        return ["-mcmodel=medany"]
    return []


def compile_object(mod: ir.Module, clang: str, target: str, level: int, debug: bool, output: Path,
                   filename: str) -> None:
    for fn in mod.functions:
        if not fn.is_declaration:
            fn.attributes.add("noredzone")   # an interrupt may write below the stack pointer
            # Address 0 can be memory. llvmlite does not know this attribute, so its check is skipped.
            set.add(fn.attributes, "null_pointer_is_valid")
    mod.triple = target
    with tempfile.TemporaryDirectory() as td:
        ll = Path(td) / "program.ll"
        ll.write_text(str(mod), encoding="utf-8")
        proc = subprocess.run(
            [clang, f"--target={target}", f"-O{level}", *(["-g"] if debug else []), "-ffreestanding", "-fno-pic",
             "-Wno-override-module", "-Wno-unused-command-line-argument", *_machine_flags(target),
             "-c", str(ll), "-o", str(output)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise CompileError(Diagnostic(filename, 1, 1, 1, f"cannot compile for `{target}`: {proc.stderr.strip()}"))
