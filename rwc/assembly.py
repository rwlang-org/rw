"""Functions whose body is instructions of the processor (spec 132):

    extern "asm" def timer_frequency() -> usize:
        "mrs {result}, cntfrq_el0"
"""

from __future__ import annotations

import platform
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from llvmlite import ir

from . import ast_nodes as A
from . import types as T
from .diagnostics import CompileError, Diagnostic

if TYPE_CHECKING:
    from .loader import LoadedProgram
    from .sema import FuncSig, SemaResult

RESULT = "result"

_PART = re.compile(r"\{\{|\}\}|\{(\w*)(?::(\w+))?\}|[{}]")
# What any instruction may change. LLVM ignores those that the processor does not have.
_ALWAYS = ("memory", "cc", "flags", "dirflag", "fpsr")


@dataclass
class Template:
    """The instructions, taken apart."""
    parts: list[str | tuple[str, str]] = field(default_factory=list)   # text, or (name, register)
    registers: dict[str, str] = field(default_factory=dict)            # of each name; "" is any
    overwritten: list[str] = field(default_factory=list)               # `{:x1}`
    places: list[tuple[int, int]] = field(default_factory=list)        # of each line, in the source


def host_arch() -> str:
    return {"arm64": "aarch64", "AMD64": "x86_64"}.get(platform.machine(), platform.machine())


def parse(fn: A.FuncDef) -> Template:
    """Raises ValueError with (message, line, col)."""
    assert fn.asm is not None
    names = {p.name for p in fn.params}
    out = Template()
    for i, literal in enumerate(fn.asm):
        def fail(message: str, at: A.StringLit = literal) -> ValueError:
            return ValueError(message, at.line, at.col)
        text = literal.value
        out.places += [(literal.line, literal.col)] * (text.count("\n") + 1)
        if i:
            out.parts.append("\n")
        end = 0
        for m in _PART.finditer(text):
            out.parts.append(text[end:m.start()])
            end = m.end()
            if m[0] in ("{{", "}}"):
                out.parts.append(m[0][0])
                continue
            if m[1] is None:
                raise fail(f"`{m[0]}` has no partner; write `{m[0] * 2}` for a brace in an instruction")
            name, register = m[1], m[2] or ""
            if not name:
                if not register:
                    raise fail("expected the name of a parameter, or `result`, in `{}`")
                if register not in out.overwritten:
                    out.overwritten.append(register)
            elif name not in names and name != RESULT:
                raise fail(f"`{name}` is not a parameter of `{fn.name}`")
            else:
                known = out.registers.get(name, "")
                if known and register and known != register:
                    raise fail(f"`{name}` cannot be in both `{known}` and `{register}`")
                out.registers[name] = known or register
            out.parts.append((name, register))
        out.parts.append(text[end:])
    return out


def check(fn: A.FuncDef, params: list[tuple[str, T.Type]], result: T.Type, filename: str) -> None:
    def fail(message: str, line: int, col: int, length: int) -> CompileError:
        return CompileError(Diagnostic(filename, line, col, length, message))
    for (name, ty), node in zip(params, fn.params, strict=True):
        if name == RESULT:
            raise fail("a parameter of an assembly function cannot be named `result`", node.line, node.col, len(name))
        if not _in_register(ty):
            raise fail(f"parameter `{name}` of assembly function `{fn.name}` cannot be `{ty}`: only integers, bool, "
                       "and ptr[T] can be in a register", node.line, node.col, len(name))
    if result is not T.VOID and not _in_register(result):
        raise fail(f"the return type of assembly function `{fn.name}` cannot be `{result}`: only integers, bool, "
                   "and ptr[T] can be in a register", fn.line, fn.col, len(fn.name))
    try:
        used = parse(fn).registers
    except ValueError as e:
        message, line, col = e.args
        raise fail(message, line, col, 1) from None
    for node in fn.params:
        if node.name not in used:
            raise fail(f"the instructions do not use `{{{node.name}}}`", node.line, node.col, len(node.name))
    if result is T.VOID and RESULT in used:
        raise fail(f"`{fn.name}` has no result", fn.line, fn.col, len(fn.name))
    if result is not T.VOID and RESULT not in used:
        raise fail("no instruction gives the `{result}`", fn.line, fn.col, len(fn.name))


def _in_register(ty: T.Type) -> bool:
    return T.is_integer(ty) or ty is T.BOOL or isinstance(ty, T.PtrType)


def _escape(text: str) -> str:
    return "".join(c if " " <= c <= "~" and c not in '"\\' else "".join(f"\\{b:02x}" for b in c.encode())
                   for c in text)


def _whole(register: str, arch: str) -> str:
    """One name for the names of the parts of a register."""
    if arch == "aarch64":
        return re.sub(r"^w(?=\d)", "x", register)
    if arch == "x86_64":
        for pattern in (r"[re]?([abcd])[xlh]", r"[re]?([sd]i|[sb]p)l?", r"(r\d+)[dwb]?"):
            if m := re.fullmatch(pattern, register):
                return m[1]
    return register


def emit(out: ir.Function, sig: FuncSig, arch: str) -> None:
    """The body of `out`: the instructions, and what moves values to and from
    registers."""
    template = parse(sig.node)
    b = ir.IRBuilder(out.append_basic_block("entry"))
    registers = template.registers

    def register_type(name: str, ty: ir.Type) -> ir.IntType:
        # A narrow value is extended, as the whole register can be read.
        least = {"x86_64": 8, "aarch64": 32}.get(arch, 64)
        if arch == "aarch64" and re.fullmatch(r"x\d+", registers[name]):
            least = 64
        return ir.IntType(max(least, 64 if isinstance(ty, ir.PointerType) else ty.width))

    operands: dict[str, int] = {}
    constraints: list[str] = []
    outputs: list[ir.Type] = []
    taken = {_whole(registers[name], arch): i for i, (name, _) in enumerate(sig.params) if registers[name]}
    of_result = _whole(registers.get(RESULT, ""), arch)
    result_type = out.function_type.return_type
    has_result = sig.return_type is not T.VOID
    if has_result:
        operands[RESULT] = 0
        outputs.append(register_type(RESULT, result_type))
        # Not in the register of a parameter, which a later instruction may read, unless the source says so.
        register = registers[RESULT]
        constraints.append(f"={{{register}}}" if of_result in taken
                           else f"=&{{{register}}}" if register else "=&r")
    inputs: list[ir.Value] = []
    clobbers = []
    for register in template.overwritten:
        whole = _whole(register, arch)
        if whole == of_result:
            continue
        if whole in taken:
            # A register cannot be an input and clobbered: it is a second output.
            i = taken[whole]
            name = sig.params[i][0]
            outputs.append(register_type(name, out.args[i].type))
            constraints.append(f"={{{registers[name]}}}")
        else:
            clobbers.append(register)
    for (name, ty), arg in zip(sig.params, out.args, strict=True):
        operands[name] = len(constraints)
        constraints.append(f"{{{registers[name]}}}" if registers[name] else "r")
        to = register_type(name, arg.type)
        if isinstance(arg.type, ir.PointerType):
            value = b.ptrtoint(arg, to)
        elif arg.type.width == to.width:
            value = arg
        else:
            value = b.sext(arg, to) if isinstance(ty, T.IntType) and ty.signed else b.zext(arg, to)
        inputs.append(value)
    constraints += [f"~{{{r}}}" for r in (*clobbers, *_ALWAYS)]

    types = [*outputs, *(v.type for v in inputs)]

    def text(part: str | tuple[str, str]) -> str:
        if isinstance(part, str):
            return part.replace("$", "$$")
        name, register = part
        if not name:
            return f"%{register}" if arch == "x86_64" else register
        i = operands[name]
        return f"${{{i}:w}}" if arch == "aarch64" and types[i].width == 32 else f"${{{i}}}"

    returns = ir.VoidType() if not outputs else outputs[0] if len(outputs) == 1 else ir.LiteralStructType(outputs)
    call = b.asm(ir.FunctionType(returns, [v.type for v in inputs]), _escape("".join(map(text, template.parts))),
                 ",".join(constraints), inputs, True)
    if sig.never:
        b.call(b.module.declare_intrinsic("llvm.trap", (), ir.FunctionType(ir.VoidType(), [])), [])
        b.unreachable()
    elif not has_result:
        b.ret_void()
    else:
        value = b.extract_value(call, 0) if len(outputs) > 1 else call
        if isinstance(result_type, ir.PointerType):
            value = b.inttoptr(value, result_type)
        elif sig.return_type is T.BOOL:
            value = b.zext(b.icmp_unsigned("!=", value, ir.Constant(value.type, 0)), result_type)
        elif value.type.width != result_type.width:
            value = b.trunc(value, result_type)
        b.ret(value)


def _functions(sema: SemaResult) -> Iterator[tuple[str | None, FuncSig]]:
    return ((module, sig) for (module, _), sig in sema.functions.items() if sig.node.asm is not None)


def verify(program: LoadedProgram, sema: SemaResult, clang: str, triple: str, flags: list[str]) -> None:
    """Have the assembler read the instructions, to report an error where it is
    in the source. The linker would report it otherwise, or LLVM would end the
    compiler in the REPL."""
    found = list(_functions(sema))
    for module, sig in found:
        seen: dict[str, str] = {}
        for p in sig.node.params:
            register = _whole(parse(sig.node).registers[p.name], arch_of(triple))
            if register and register in seen:
                path = program.paths[program.root_name if module is None else module]
                with program.locating_errors():
                    raise CompileError(Diagnostic(path, p.line, p.col, len(p.name),
                                                  f"`{p.name}` cannot be in the same register as `{seen[register]}`"))
            seen[register] = p.name
    if not found or not _assemble([sig for _, sig in found], clang, triple, flags):
        return
    errors = []
    for module, sig in found:
        stderr = _assemble([sig], clang, triple, flags)
        if not stderr:
            continue
        m = re.search(r"<inline asm>:(\d+):\d+: error: (.*)", stderr)
        places = parse(sig.node).places
        line, col = places[min(int(m[1]), len(places)) - 1] if m else places[0]
        message = m[2] if m else next((s.split("error: ", 1)[1] for s in stderr.splitlines() if "error: " in s),
                                      stderr.strip())
        path = program.paths[program.root_name if module is None else module]
        errors.append(Diagnostic(path, line, col, 1, f"the assembler for `{triple}` reports: {message}"))
    if errors:
        with program.locating_errors():
            raise CompileError(*errors)


def _assemble(sigs: list[FuncSig], clang: str, triple: str, flags: list[str]) -> str:
    from .irgen import llvm_type_of
    mod = ir.Module()
    mod.triple = triple
    arch = arch_of(triple)
    for i, sig in enumerate(sigs):
        fn = ir.Function(mod, ir.FunctionType(llvm_type_of(sig.return_type), [llvm_type_of(t) for _, t in sig.params]),
                         f"f{i}")
        emit(fn, sig, arch)
        # An unknown name of a register is an error for an operand only.
        for register in parse(sig.node).overwritten:
            probe = ir.Function(mod, ir.FunctionType(ir.VoidType(), []), f"f{i}.{register}")
            b = ir.IRBuilder(probe.append_basic_block())
            b.asm(ir.FunctionType(ir.IntType(64), []), "", f"={{{register}}}", [], True)
            b.ret_void()
    done = subprocess.run([clang, f"--target={triple}", *flags, "-Wno-override-module",
                           "-Wno-unused-command-line-argument", "-c", "-x", "ir", "-", "-o", "/dev/null"],
                          input=str(mod), capture_output=True, text=True)
    return done.stderr or "the assembler failed" if done.returncode else ""


def arch_of(triple: str) -> str:
    arch = triple.split("-")[0]
    return "aarch64" if arch.startswith(("aarch64", "arm64")) else arch
