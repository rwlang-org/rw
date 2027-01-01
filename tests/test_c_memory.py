"""Memory through C pointers (spec 129)."""

from __future__ import annotations

import re
import subprocess

import pytest

from rwc import types as T
from rwc.diagnostics import CompileError
from rwc.driver import compile_source, emit_ir
from rwc.loader import load_program
from rwc.sema import analyze_program


def _main(*lines: str) -> str:
    return "def main() -> int:\n" + "".join(f"    {line}\n" for line in lines) + "    return 0\n"


def _run(tmp_path, source: str, **options) -> str:
    exe = tmp_path / "t"
    compile_source(source, str(tmp_path / "t.rw"), exe, **options)
    return subprocess.run([exe], check=True, capture_output=True, text=True, timeout=30).stdout


@pytest.mark.parametrize("opt", [0, 2])
@pytest.mark.parametrize("type_, value, shown", [
    ("i8", "-128", "-128"), ("u8", "255", "255"), ("i16", "-2", "-2"), ("u16", "65535", "65535"),
    ("i32", "-3", "-3"), ("u32", "4294967295", "4294967295"), ("int", "-4", "-4"), ("usize", "5", "5"),
    ("float", "1.5", "1.5"), ("bool", "true", "true"),
])
def test_round_trip(tmp_path, type_, value, shown, opt):
    """Also that a store does not touch its neighbors."""
    zero = {"float": "0.0", "bool": "false"}.get(type_, "0")
    out = _run(tmp_path, 'extern "c" def calloc(n: usize, size: usize) -> ptr[void]\n\n' + _main(
        f"xs: ptr[{type_}] = ptr_cast(calloc(3, 8))",
        f"ptr_store(ptr_add(xs, 1), {value})",
        "print(ptr_load(ptr_add(xs, 1)))",
        f"print(ptr_load(xs) == {zero} and ptr_load(ptr_add(xs, 2)) == {zero})",
        f"ptr_store_volatile(ptr_add(xs, 2), {value})",
        "print(ptr_load_volatile(ptr_add(ptr_add(xs, 3), -1)))"), opt_level=opt)
    assert out == f"{shown}\ntrue\n{shown}\n"


def test_cells_are_managed(tmp_path):
    """A cell lives as long as a pointer to it, also one inside another."""
    assert _run(tmp_path, _main(
        "cells = [ptr_new(ptr_new(i)) for i in range(1000)]",
        "for _ in range(200000):",
        "    ptr_new(7)",
        "gc_collect()",
        "total = 0",
        "for c in cells:",
        "    total += ptr_load(ptr_load(c))",
        "print(total)")) == "499500\n"


def test_addresses(tmp_path):
    assert _run(tmp_path, _main(
        "p: ptr[u16] = ptr_from_addr(4096)", "print(ptr_addr(ptr_add(p, 3)))", "print(ptr_addr(ptr_add(p, -1)))",
        "q: ptr[u8] = ptr_cast(p)", "print(ptr_addr(ptr_add(q, 3)))",
        "print(ptr_is_null(ptr_from_addr(0)))")) == "4102\n4094\n4099\ntrue\n"


def test_volatile_accesses_stay(tmp_path):
    """The optimizer may drop or join ordinary ones only."""
    source = _main(
        "p: ptr[u32] = ptr_from_addr(4096)", "ptr_store_volatile(p, 1)", "ptr_store_volatile(p, 1)",
        "ptr_load_volatile(p)", "ptr_load_volatile(p)", "ptr_store(p, 2)", "ptr_store(p, 2)", "ptr_load(p)")
    ll = tmp_path / "t.ll"
    ll.write_text(emit_ir(source, str(tmp_path / "t.rw")))
    ir = subprocess.run(["clang", "-Wno-override-module", "-O2", "-S", "-emit-llvm", "-o", "-", ll],
                        check=True, capture_output=True, text=True).stdout
    bodies = [f for f in re.findall(r"^define .*?^}", ir, re.S | re.M) if "volatile" in f]
    assert bodies   # also where it was inlined
    for body in bodies:
        assert len(re.findall(r"store volatile i32 1", body)) == 2
        assert len(re.findall(r"load volatile i32", body)) == 2
        assert len(re.findall(r"store i32 2", body)) == 1


def _types(source: str) -> dict:
    return analyze_program(load_program(source, "t.rw"), filename="t.rw").local_types


def test_types():
    got = _types(_main("a = ptr_new(1)", "b: ptr[u8] = ptr_new(1)", "c = ptr_from_addr(8)", "d = ptr_load(b)",
                       "e = ptr_add(b, 1)", "f = ptr_addr(a)"))
    assert [got[(None, "main", n)] for n in "abcdef"] == [
        T.PtrType(T.INT), T.PtrType(T.U8), T.PtrType(T.VOID), T.U8, T.PtrType(T.U8), T.U64]


@pytest.mark.parametrize("line, message", [
    ("ptr_load(3)", "ptr_load argument must be a ptr, found `int`"),
    ("ptr_store(3, 4)", "ptr_store first argument must be a ptr"),
    ("ptr_load(ptr_from_addr(8))", "ptr_load cannot be used on a `ptr[void]`"),
    ("ptr_add(ptr_from_addr(8), 1)", "ptr_add cannot be used on a `ptr[void]`"),
    ("ptr_store(cstr(\"a\"), 256)", "out of range for `u8`"),
    ("ptr_store(cstr(\"a\"), \"b\")", "ptr_store second argument must be `u8`, found `string`"),
    ("ptr_add(cstr(\"a\"), 1.0)", "ptr_add second argument must be `int`, found `float`"),
    ("ptr_new(\"a\")", "ptr_new cannot hold a `string`"),
    ("p = ptr_cast(cstr(\"a\"))", "ptr_cast needs to know the type"),
    ("ptr_addr()", "ptr_addr takes 1 argument, got 0"),
    ("ptr_from_addr(-1)", "out of range"),
])
def test_errors(line, message):
    with pytest.raises(CompileError) as e:
        _types(_main(line))
    assert message in e.value.diagnostic.message


def test_programs_may_have_functions_with_these_names(tmp_path):
    source = "def ptr_load(s: string) -> string:\n    return s\n\n" + _main('print(ptr_load("mine"))')
    assert _run(tmp_path, source) == "mine\n"
