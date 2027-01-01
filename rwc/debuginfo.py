"""Debug information for `rwc build -g` (spec 120): LLVM metadata, which clang
turns into DWARF.

It says which source line and lexical scope each instruction comes from, and
where the locals are and how their types are laid out. Without `-g` none of
this runs.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from llvmlite import ir

from . import ast_nodes as A
from . import types as T
from .loader import LoadedProgram

if TYPE_CHECKING:
    from .irgen import FunctionCtx

_POINTER_BITS = 64


def _layout(t: ir.Type) -> tuple[int, int]:
    """Size and alignment in bits of a type that llvm_type_of returns."""
    if isinstance(t, ir.IntType):
        return t.width, t.width
    if isinstance(t, ir.LiteralStructType):
        return _offsets(t)[1:]
    return 64, 64   # a pointer or a double


def _offsets(t: ir.LiteralStructType) -> tuple[list[int], int, int]:
    """Where the elements of a struct start, and its size and alignment."""
    offsets, at, align = [], 0, 8
    for elem in t.elements:
        size, a = _layout(elem)
        at = (at + a - 1) // a * a
        offsets.append(at)
        at, align = at + size, max(align, a)
    return offsets, (at + align - 1) // align * align, align


class DebugInfo:
    """The debug metadata of one LLVM module. A scope is a function or a block
    in it; FunctionCtx.scope is the current one."""

    def __init__(self, mod: ir.Module, program: LoadedProgram, optimized: bool,
                 llvm_type: Callable[[T.Type], ir.Type],
                 record_type: Callable[[T.ClassType], ir.LiteralStructType]) -> None:
        self._mod, self._program = mod, program
        self._llvm_type, self._record_type = llvm_type, record_type
        self._types: dict[T.Type, Any] = {}
        self._building: set[T.Type] = set()
        self._unit = self._node("DICompileUnit", distinct=True, **{
            # Debuggers have no expression parser for rw; with C, `p x + 1` works.
            "language": ir.DIToken("DW_LANG_C99"),
            "file": self._file(program.paths.get(program.root_name, "<input>")),
            "producer": "rwc", "isOptimized": optimized, "runtimeVersion": 0, "emissionKind": ir.DIToken("FullDebug")})
        mod.add_named_metadata("llvm.dbg.cu", self._unit)
        i32 = ir.IntType(32)
        for name, version in (("Dwarf Version", 4), ("Debug Info Version", 3)):
            mod.add_named_metadata("llvm.module.flags", mod.add_metadata([i32(2), name, i32(version)]))
        meta = ir.MetaDataType()
        self._declare = ir.Function(mod, ir.FunctionType(ir.VoidType(), [meta] * 3), "llvm.dbg.declare")
        self._no_expr = self._node("DIExpression")

    def _node(self, kind: str, distinct: bool = False, **operands: Any) -> Any:
        return self._mod.add_debug_info(kind, operands, is_distinct=distinct)

    def _file(self, path: str) -> Any:
        directory, name = os.path.split(os.path.abspath(path))
        return self._node("DIFile", filename=name, directory=directory)

    def _place(self, module: str | None, line: int) -> tuple[Any, int]:
        path = self._program.paths.get(self._program.root_name if module is None else module, "<input>")
        file, line = self._program.locate(path, line)
        return self._file(file), line

    # ---------- code ----------
    def enter_function(self, ctx: FunctionCtx, node: A.FuncDef) -> None:
        file, line = self._place(ctx.func_key[0], node.line)
        ctx.scope = self._node("DISubprogram", distinct=True, **{
            "name": ctx.func_key[1], "linkageName": ctx.function.name, "scope": file, "file": file, "line": line,
            "scopeLine": line, "type": self._node("DISubroutineType", types=self._mod.add_metadata([None])),
            "spFlags": ir.DIToken("DISPFlagDefinition"), "unit": self._unit})
        ctx.function.set_metadata("dbg", ctx.scope)
        ctx.builder.debug_metadata = self._node("DILocation", line=line, column=1, scope=ctx.scope)

    def locate(self, ctx: FunctionCtx, node: Any) -> None:
        """The instructions that follow come from `node`."""
        _, line = self._place(ctx.func_key[0], node.line)
        ctx.builder.debug_metadata = self._node("DILocation", line=line, column=node.col, scope=ctx.scope)

    @contextmanager
    def block(self, ctx: FunctionCtx, stmts: list[A.Stmt]) -> Iterator[None]:
        """A scope for the statements of a block. The body of the function
        has the scope of the function."""
        outer, at = ctx.scope, ctx.builder.debug_metadata
        if ctx.in_body and stmts:
            file, line = self._place(ctx.func_key[0], stmts[0].line)
            ctx.scope = self._node("DILexicalBlock", distinct=True, scope=outer, file=file, line=line,
                                   column=stmts[0].col)
        was, ctx.in_body = ctx.in_body, True
        bound, ctx.bound = ctx.bound, []
        if stmts:
            self.locate(ctx, stmts[0])
        for name, t, slot in bound:
            self.declare(ctx, name, t, slot)
        try:
            yield
        finally:
            ctx.scope, ctx.in_body, ctx.builder.debug_metadata = outer, was, at

    def declare(self, ctx: FunctionCtx, name: str, t: T.Type, slot: ir.Value, arg: int = 0) -> None:
        """The local `name` lives in `slot`. Parameters count from 1."""
        if name.startswith("__") or not name.isidentifier():
            return   # made by the compiler
        at = ctx.builder.debug_metadata
        fields = {"name": name, "scope": ctx.scope, "file": self._place(ctx.func_key[0], 1)[0],
                  "line": dict(at.operands)["line"], "type": self._type(t)}
        if arg:
            fields["arg"] = arg
        ctx.builder.call(self._declare, [slot, self._node("DILocalVariable", **fields), self._no_expr])

    # ---------- types ----------
    def _type(self, t: T.Type) -> Any:
        if t in self._building:
            return self._pointer(f"{t}", None)   # a record that contains itself
        if t not in self._types:
            self._building.add(t)
            self._types[t] = self._new_type(t)
            self._building.remove(t)
        return self._types[t]

    def _basic(self, name: str, encoding: str, bits: int) -> Any:
        return self._node("DIBasicType", name=name, size=bits, encoding=ir.DIToken(f"DW_ATE_{encoding}"))

    def _pointer(self, name: str, to: Any) -> Any:
        return self._node("DIDerivedType", tag=ir.DIToken("DW_TAG_typedef"), name=name, baseType=self._node(
            "DIDerivedType", tag=ir.DIToken("DW_TAG_pointer_type"), baseType=to, size=_POINTER_BITS))

    def _struct(self, name: str, layout: ir.LiteralStructType, members: list[tuple[str, Any]]) -> Any:
        offsets, size, _ = _offsets(layout)
        elements = [
            self._node("DIDerivedType", tag=ir.DIToken("DW_TAG_member"), name=field, baseType=base,
                       size=_layout(elem)[0], offset=offset)
            for (field, base), elem, offset in zip(members, layout.elements, offsets, strict=True)]
        return self._node("DICompositeType", tag=ir.DIToken("DW_TAG_structure_type"), name=name, size=size,
                          elements=self._mod.add_metadata(elements))

    def _new_type(self, t: T.Type) -> Any:
        layout = self._llvm_type(t)
        name = str(t)
        i64 = self._basic("int", "signed", 64)
        if isinstance(t, T.IntType):
            return self._basic(name, "signed" if t.signed else "unsigned", t.bits)
        if t is T.FLOAT:
            return self._basic(name, "float", 64)
        if t is T.BOOL:
            return self._basic(name, "boolean", 8)
        if t is T.STRING or t is T.BYTES:
            char = self._basic("char", "signed_char", 8) if t is T.STRING else self._basic("u8", "unsigned", 8)
            return self._struct(name, layout, [("len", i64), ("ptr", self._pointer("data", char))])
        if isinstance(t, T.EnumType):
            tag = self._node("DICompositeType", tag=ir.DIToken("DW_TAG_enumeration_type"), name=t.short_name, size=64,
                             baseType=i64, elements=self._mod.add_metadata([
                                 self._node("DIEnumerator", name=v, value=i) for i, v in enumerate(t.variants)]))
            box = self._pointer("box", None)
            return self._struct(name, layout, [("variant", tag), ("values", box)]) if t.has_data else tag
        if isinstance(t, T.ListType):
            return self._struct(name, layout, [
                ("len", i64), ("cap", i64), ("data", self._pointer("elements", self._type(t.elem)))])
        if isinstance(t, T.OptionType):
            return self._struct(name, layout, [("is_some", i64), ("value", self._type(t.inner))])
        if isinstance(t, T.ResultType):
            return self._struct(name, layout, [("is_ok", i64), ("ok", self._type(t.ok)), ("err", self._type(t.err))])
        if isinstance(t, T.TupleType):
            return self._struct(name, layout, [(f"_{i}", self._type(e)) for i, e in enumerate(t.elems)])
        if isinstance(t, T.FunctionType):
            pointer = self._pointer("pointer", None)
            return self._struct(name, layout, [("code", pointer), ("env", pointer)])
        if isinstance(t, T.ClassType):
            return self._pointer(name, self._struct(
                name, self._record_type(t), [(f, self._type(ft)) for f, ft in t.fields]))
        return self._pointer(name, None)   # a handle of the runtime, or a C pointer
