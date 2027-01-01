"""Driver: glue between Python compiler stages and clang/linker.

End-to-end:
    .rw -> tokens -> AST -> Sema -> ir.Module -> .ll on disk -> clang -> executable
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from llvmlite import binding as llvm_binding

from . import assembly
from .ast_nodes import Module as ASTModule
from .diagnostics import CompileError, Diagnostic, WarningPolicy
from .freestanding import compile_object, default_target, machine_flags
from .irgen import generate as irgen_generate
from .lexer import LexerError
from .loader import load_program
from . import __version__
from .parser import ParserError
from .resources import cache_dir, rw_home
from .sema import analyze_program


def _find_runtime_dir() -> Path:
    """Locate the C runtime directory (see rwc/resources.py)."""
    return rw_home() / "runtime"


def _ensure_runtime_built(rt_dir: Path) -> Path:
    """Build `librw.a` on first use if it's missing. An installed copy may
    be read-only; then the sources are copied to the user cache and built
    there."""
    lib = rt_dir / "librw.a"
    if lib.exists():
        return lib
    if not rt_dir.exists():
        raise CompileError(Diagnostic(
            "<driver>", 1, 1, 1,
            f"runtime directory not found at {rt_dir}",
        ))
    if not os.access(rt_dir, os.W_OK):
        home = cache_dir() / __version__
        cached = home / "runtime" / "librw.a"
        if cached.exists():
            return cached
        for name, src in (("runtime", rt_dir), ("scripts", rt_dir.parent / "scripts")):
            # copyfile, not copy2: the copies must be writable for make.
            shutil.copytree(src, home / name, dirs_exist_ok=True, copy_function=shutil.copyfile,
                            ignore=shutil.ignore_patterns("*.o", "*.a"))
            for d, _, _ in os.walk(home / name):
                os.chmod(d, 0o755)
        rt_dir, lib = home / "runtime", cached
    res = subprocess.run(["make", "-C", str(rt_dir)], capture_output=True, text=True)
    if res.returncode != 0:
        raise CompileError(Diagnostic(
            "<driver>", 1, 1, 1,
            f"failed to build C runtime: {res.stderr.strip()}",
        ))
    return lib


# LLVM optimization level when neither -O nor $RW_OPT_LEVEL is given (spec 70).
DEFAULT_OPT_LEVEL = 2


def resolve_opt_level(level: Optional[int]) -> int:
    if level is None:
        env = os.environ.get("RW_OPT_LEVEL", "")
        level = int(env) if env.isdigit() else DEFAULT_OPT_LEVEL
    if not 0 <= level <= 3:
        raise CompileError(Diagnostic("<rwc>", 1, 1, 1, f"optimization level must be 0-3, got {level}"))
    return level


_GC_FLAGS: Optional[list] = None


def gc_link_flags() -> list:
    """Linker flags for the Boehm GC (spec 67), found by
    scripts/gc-prefix.sh (RW_GC_PREFIX overrides it)."""
    global _GC_FLAGS
    if _GC_FLAGS is None:
        script = rw_home() / "scripts" / "gc-prefix.sh"
        res = subprocess.run(["sh", str(script)], capture_output=True, text=True)
        if res.returncode != 0:
            raise CompileError(Diagnostic(
                "<rwc>", 1, 1, 1,
                res.stderr.strip() or "Boehm GC (bdw-gc) not found",
            ))
        prefix = res.stdout.strip()
        flags = []
        if prefix not in ("/usr", "/usr/local"):
            flags += [f"-L{prefix}/lib", f"-Wl,-rpath,{prefix}/lib"]
        _GC_FLAGS = flags + ["-lgc"]
    return list(_GC_FLAGS)


def _find_clang() -> str:
    clang = shutil.which("clang") or shutil.which("cc")
    if not clang:
        raise CompileError(Diagnostic(
            "<driver>", 1, 1, 1,
            "could not find `clang` or `cc` on PATH",
        ))
    return clang


@dataclass
class CompileResult:
    output: Path


def compile_source(
    source: str,
    filename: str,
    output: Optional[Path] = None,
    *,
    target_triple: Optional[str] = None,
    checked: bool = True,
    debug: bool = False,
    opt_level: Optional[int] = None,
    warnings: Optional[WarningPolicy] = None,
    link_libs: Sequence[str] = (),
    link_dirs: Sequence[str] = (),
    incremental: Optional[bool] = None,
) -> CompileResult:
    """Compile a single rw source string to a native executable. `checked`
    keeps the run-time checks for integer division (spec 42). `opt_level`
    (0-3) is the LLVM optimization level (spec 70); None means
    $RW_OPT_LEVEL, else the default. Warnings go to `warnings`, or are
    dropped when it is None (spec 73). `debug` adds debug information and
    makes the default level 0 (spec 120). `incremental` compiles each module
    on its own and keeps the results for the next time (spec 126); None means
    $RW_INCREMENTAL."""
    level = 0 if debug and opt_level is None else resolve_opt_level(opt_level)
    debug_kind = ("optimized" if level else "plain") if debug else None
    triple = target_triple or llvm_binding.get_default_triple()
    if incremental is None:
        incremental = os.environ.get("RW_INCREMENTAL", "") not in ("", "0")
    clang = _find_clang()
    objects: list[Path] = []
    ir_text = ""
    try:
        program = load_program(source, filename)
        if incremental:
            from .incremental import build_objects   # only now: importing it takes a while
            objects = build_objects(
                program, filename, clang=clang, triple=triple, level=level, checked=checked, debug=debug_kind,
                on_warnings=warnings.apply if warnings is not None else lambda _: None)
        else:
            sema = analyze_program(program, filename=filename)
            if warnings is not None:
                warnings.apply(sema.warnings)
            assembly.verify(program, sema, clang, triple, [])
            llmod = irgen_generate(program, sema, checked, debug_kind, triple=triple)
            llmod.triple = triple
            ir_text = str(llmod)
    except LexerError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e
    except ParserError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e
    except CompileError:
        raise

    if output is None:
        output = Path(filename).with_suffix("")

    rt_dir = _find_runtime_dir()
    librw = _ensure_runtime_built(rt_dir)

    with tempfile.TemporaryDirectory() as td:
        if not incremental:
            objects = [Path(td) / "program.ll"]
            objects[0].write_text(ir_text, encoding="utf-8")
        # -lm: math intrinsics (llvm.pow/exp/log/sin/cos, ...) may be lowered
        # to libm calls (e.g. `pow`) by the backend. macOS bundles these in
        # libSystem, but GNU/Linux requires explicit linking against libm.
        # -L / -l for the C libraries of extern "c" functions (spec 81).
        user_link = [f"-L{d}" for d in link_dirs] + [f"-l{lib}" for lib in link_libs]
        # With -g, clang runs dsymutil on macOS, which collects the DWARF in
        # OUTPUT.dSYM before the temporary object file is gone.
        cmd = [clang, f"-O{level}", *(["-g"] if debug else []), *map(str, objects), str(librw), "-o", str(output),
               *user_link, *gc_link_flags(), "-lpthread", "-lm"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise CompileError(Diagnostic(
                filename, 1, 1, 1,
                f"linker error: {proc.stderr.strip()}",
            ))
        if incremental and debug and sys.platform == "darwin":
            # clang leaves this out when it gets only object files.
            subprocess.run(["dsymutil", str(output)], capture_output=True, check=False)

    return CompileResult(output=Path(output))


def compile_freestanding(source: str, filename: str, output: Path, *, target: Optional[str] = None,
                         checked: bool = True, debug: bool = False, opt_level: Optional[int] = None,
                         warnings: Optional[WarningPolicy] = None) -> None:
    """Compile to an object file for a program without an operating system
    (spec 131). The entry point and the rest of linking are up to the user."""
    level = 0 if debug and opt_level is None else resolve_opt_level(opt_level)
    clang, target = _find_clang(), target or default_target()
    try:
        program = load_program(source, filename)
        sema = analyze_program(program, filename=filename, require_main=False)
        if warnings is not None:
            warnings.apply(sema.warnings)
        assembly.verify(program, sema, clang, target, machine_flags(target))
        mod = irgen_generate(program, sema, checked, ("optimized" if level else "plain") if debug else None,
                             freestanding=True, triple=target)
    except (LexerError, ParserError) as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e
    compile_object(mod, clang, target, level, debug, output, filename)


def emit_ir(source: str, filename: str, checked: bool = True) -> str:
    """Generate LLVM IR text for a source string without invoking the linker."""
    program = load_program(source, filename)
    sema = analyze_program(program, filename=filename)
    llmod = irgen_generate(program, sema, checked)
    llmod.triple = llvm_binding.get_default_triple()
    return str(llmod)


def check_source(source: str, filename: str, warnings: Optional[WarningPolicy] = None) -> None:
    """Parse and type-check without generating code (`rwc check`, spec 48).
    The file may be a library without `main`. Raises CompileError with every
    error found (spec 84)."""
    try:
        program = load_program(source, filename)
        sema = analyze_program(program, filename=filename, require_main=False)
        if warnings is not None:
            warnings.apply(sema.warnings)
    except LexerError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e
    except ParserError as e:
        raise CompileError(Diagnostic(filename, e.line, e.col, e.length, e.message)) from e


def check_directory(path: Path, warnings: Optional[WarningPolicy] = None) -> None:
    """Like check_source, for the directory module at `path` (spec 117)."""
    if not path.name.isidentifier():   # such as `.`
        path = Path(os.path.relpath(path.resolve().parent)) / path.resolve().name
    # As a file next to the directory would see it.
    check_source(f"import {path.name}\n", str(path.parent / "rwc_check.rw"), warnings)


def emit_ast(source: str, filename: str) -> ASTModule:
    """Return the entry module AST (imports resolved & parsed, not merged)."""
    return load_program(source, filename).root


def run_executable(path: Path) -> int:
    """Execute a built binary, propagating stdout/stderr."""
    proc = subprocess.run([str(path)])
    return proc.returncode
