"""LLVM IR generation using llvmlite.ir.

Generates a module for a checked rw program. User function `main` is renamed
to `@rw_user_main` and a real C `@main` is synthesized that calls
`rw_init` / `rw_user_main` / `rw_shutdown` and returns the i32-truncated result.

This file covers the *synchronous* subset (functions, literals, binops,
if/while, print, calls). spawn/await are handled in the same file but
delegated to a dedicated routine in Step 8.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, Union

from llvmlite import ir

from . import assembly
from . import ast_nodes as A
from . import types as T
from .debuginfo import DebugInfo
from .diagnostics import deep_recursion, too_deep
from .freestanding import add_support, check_references
from .loader import LoadedProgram
from .sema import Cell, FuncKey, SemaResult


# ---------- LLVM type helpers ----------

I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
F64 = ir.DoubleType()
I8P = I8.as_pointer()
RW_STR_TY = ir.LiteralStructType([I64, I8P])  # { i64 len, i8* ptr }
RW_LIST_INT_TY = ir.LiteralStructType([I64, I64, I64.as_pointer()])  # {len, cap, data*}
RW_OPTION_INT_TY = ir.LiteralStructType([I64, I64])  # {tag, payload}


# A function value (spec 71): code pointer and environment (null for a
# top-level function).
FN_VALUE_TY = ir.LiteralStructType([I8P, I8P])


def _spawn_slot(t: T.Type) -> T.Type:
    """The type a Future carries through the runtime: every integer type
    travels as int (spec 80), Bytes as string, and a type the runtime has no
    slot for as a string whose pointer is a GC box (spec 86)."""
    if isinstance(t, T.IntType):
        return T.INT
    if t is T.FLOAT or t is T.BOOL or t is T.VOID:
        return t
    return T.STRING


class _VolatileLoad(ir.instructions.LoadInstr):   # llvmlite has none (spec 129)
    def descr(self, buf: List[str]) -> None:
        super().descr(buf)
        buf[-1] = buf[-1].replace("load ", "load volatile ", 1)


class _VolatileStore(ir.instructions.StoreInstr):
    def descr(self, buf: List[str]) -> None:
        super().descr(buf)
        buf[-1] = buf[-1].replace("store ", "store volatile ", 1)


def _spawn_boxed(t: T.Type) -> bool:
    """Whether a `t` result travels in a GC box (spec 86)."""
    return _spawn_slot(t) is T.STRING and t is not T.STRING and t is not T.BYTES


def llvm_type_of(t: T.Type) -> ir.Type:
    if isinstance(t, T.EnumType):
        # The variant's index (spec 77); with payloads, {index, box} where the
        # box holds the variant's values on the GC heap (spec 87).
        return ir.LiteralStructType([I64, I8P]) if t.has_data else I64
    if isinstance(t, T.IntType):
        return I64 if t.bits == 64 else ir.IntType(t.bits)
    if t is T.FLOAT:
        return F64
    if t is T.BOOL:
        return I8  # ABI: pass bool as i8
    if isinstance(t, T.PtrType):
        return I8P  # an opaque C pointer (spec 81)
    if t is T.STRING:
        return RW_STR_TY
    if t is T.BYTES:
        return RW_STR_TY
    if isinstance(t, T.ListType):
        # Every List[T] has the same {len, cap, data*} layout (spec 22).
        return RW_LIST_INT_TY
    if isinstance(t, T.OptionType):
        # {tag, value}; identical to RW_OPTION_INT_TY for Option[int] (spec 30).
        return ir.LiteralStructType([I64, llvm_type_of(t.inner)])
    if isinstance(t, T.ResultType):
        # {tag, ok, err} (spec 30).
        return ir.LiteralStructType([I64, llvm_type_of(t.ok), llvm_type_of(t.err)])
    if t is T.VOID:
        return ir.VoidType()
    if isinstance(t, T.FutureType):
        return I8P  # opaque pointer
    if isinstance(t, T.ClassType):
        return I8P  # pointer to a heap record (spec 20)
    if isinstance(t, T.DictType):
        return I8P  # pointer to a heap hash table (spec 31)
    if isinstance(t, T.ChannelType):
        return I8P  # pointer to a runtime channel (spec 44)
    if t is T.MUTEX or t is T.RWLOCK or t is T.CONDVAR:
        return I8P  # pointer to a runtime lock (specs 46 and 76)
    if isinstance(t, T.TupleType):
        return ir.LiteralStructType([llvm_type_of(e) for e in t.elems])  # by value (spec 37)
    if isinstance(t, T.FunctionType):
        # {code, env} (spec 71): code takes the environment first.
        return FN_VALUE_TY
    raise RuntimeError(f"no LLVM mapping for type {t}")


def closure_code_type(t: "T.FunctionType") -> ir.FunctionType:
    """The LLVM type of a function value's code: `R (i8* env, P1, ..., Pn)`."""
    return ir.FunctionType(llvm_type_of(t.ret), [I8P] + [llvm_type_of(p) for p in t.params])


def record_struct_type(cls: T.ClassType) -> ir.LiteralStructType:
    """In-memory layout of a record: its fields in declaration order. Record
    fields are themselves i8*, so a layout never contains another by value."""
    return ir.LiteralStructType([llvm_type_of(fty) for _, fty in cls.fields])


# ---------- IR generator ----------

class IRGen:
    def __init__(self, program: "LoadedProgram", sema: SemaResult, checked: bool = True,
                 debug: Optional[str] = None, cell: Optional[Cell] = None,
                 main_file: Optional[str] = None, freestanding: bool = False,
                 triple: Optional[str] = None) -> None:
        self._arch = assembly.arch_of(triple) if triple else assembly.host_arch()   # for spec 132
        self.program = program
        self._freestanding = freestanding   # spec 131
        self._cell = cell
        self.sema = sema
        # Run-time checks for integer division (spec 42); `--unchecked` turns
        # them off.
        self.checked = checked
        self.mod = ir.Module(name=sema.filename)
        # Use a generic target triple; the driver picks the host triple at codegen.
        self.mod.triple = ""
        self._string_const_counter = 0
        self._const_values: Dict[int, ir.Constant] = {}   # by id of the ConstValue
        self._trampoline_counter = 0
        # Map (module, name) -> ir.Function (LLVM symbol is renamed per module).
        self.funcs: Dict[FuncKey, ir.Function] = _Functions(self._declare_function)
        # Closures (spec 71): code functions by key, bodies still to emit,
        # and environment-ignoring thunks for top-level function values.
        self._closure_fns: Dict[FuncKey, ir.Function] = {}
        self._pending_closures: list = []
        self._thunks: Dict[FuncKey, ir.Function] = {}
        # `==` and str() of compound types, one function per type (spec 88).
        self._eq_fns: Dict[T.Type, ir.Function] = {}
        self._fmt_fns: Dict[T.Type, ir.Function] = {}
        # Hashing of Dict keys, and the pair of callbacks each key type hands
        # to the runtime (spec 90).
        self._hash_fns: Dict[T.Type, ir.Function] = {}
        self._key_fns: Dict[T.Type, Tuple[ir.Function, ir.Function]] = {}
        # All (module, A.Module) pairs: entry first (module=None), then imports.
        self._all_modules: List[Tuple[Optional[str], A.Module]] = [
            (None, program.root)
        ] + [(name, mod) for name, mod in program.modules.items()]
        self._declare_runtime()
        # Debug information (spec 120), only with `-g`.
        self._debug: Optional[DebugInfo] = None
        if debug is not None:
            self._debug = DebugInfo(
                self.mod, program, main_file or program.paths.get(program.root_name, "<input>"),
                debug == "optimized", llvm_type_of, record_struct_type)
            self._emit_expr = self._emit_located_expr   # type: ignore[method-assign]

    @staticmethod
    def _symbol(key: FuncKey) -> str:
        """LLVM symbol for a user function. Entry-module functions keep the
        historical `rw_user_<name>`; imported functions are qualified as
        `rw_user_<module>.<name>`. `.` cannot appear in an rw identifier, so
        the qualified form never collides with an entry function (`lib_add`)
        or another module (`a_b.c` vs `a.b_c`)."""
        module, name = key
        if module is None:
            return f"rw_user_{name}"
        return f"rw_user_{module}.{name}"

    # ---------- runtime declarations ----------
    def _declare_runtime(self) -> None:
        m = self.mod
        # print
        self._rw_print_i64 = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_print_i64")
        self._rw_print_u64 = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_print_u64")
        self._rw_print_f64 = ir.Function(m, ir.FunctionType(ir.VoidType(), [F64]), "rw_print_f64")
        self._rw_print_bool = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8]), "rw_print_bool")
        self._rw_print_str = ir.Function(m, ir.FunctionType(ir.VoidType(), [RW_STR_TY]), "rw_print_str")
        # assertion failure
        self._rw_panic_at = ir.Function(m, ir.FunctionType(ir.VoidType(), [RW_STR_TY, RW_STR_TY]), "rw_panic_at")
        self._rw_panic = ir.Function(m, ir.FunctionType(ir.VoidType(), [RW_STR_TY]), "rw_panic")
        # string ops
        self._rw_str_len = ir.Function(
            m, ir.FunctionType(I64, [RW_STR_TY]), "rw_str_len")
        self._rw_str_eq = ir.Function(
            m, ir.FunctionType(I8, [RW_STR_TY, RW_STR_TY]), "rw_str_eq")
        self._rw_str_concat = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, RW_STR_TY]), "rw_str_concat")
        # string search / conversion (spec 18)
        self._rw_str_find = ir.Function(
            m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_str_find")
        self._rw_str_slice = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, I64, I64]), "rw_str_slice")
        self._rw_str_starts_with = ir.Function(
            m, ir.FunctionType(I8, [RW_STR_TY, RW_STR_TY]), "rw_str_starts_with")
        self._rw_str_from_int = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [I64]), "rw_str_from_int")
        # Cancellation and timed waits (spec 82)
        self._rw_cancel = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_cancel")
        self._rw_cancelled = ir.Function(m, ir.FunctionType(I8, []), "rw_cancelled")
        self._rw_is_done = ir.Function(m, ir.FunctionType(I8, [I8P]), "rw_is_done")
        self._rw_wait_timeout = ir.Function(m, ir.FunctionType(I8, [I8P, I64]), "rw_wait_timeout")
        self._rw_str_from_u64 = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [I64]), "rw_str_from_u64")
        # C interop (spec 81)
        self._rw_cstr = ir.Function(m, ir.FunctionType(I8P, [RW_STR_TY]), "rw_cstr")
        self._rw_str_from_cstr = ir.Function(m, ir.FunctionType(RW_STR_TY, [I8P]), "rw_str_from_cptr")
        self._rw_bytes_from_ptr = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [I8P, I64]), "rw_bytes_from_ptr")
        # conversions and string ordering (spec 26)
        self._rw_str_from_float = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [F64]), "rw_str_from_float")
        self._rw_str_cmp = ir.Function(
            m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_str_cmp")
        # timers and clocks (spec 39)
        self._rw_sleep_ms = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_sleep_ms")
        self._rw_time_ms = ir.Function(m, ir.FunctionType(I64, []), "rw_time_ms")
        self._rw_mono_ns = ir.Function(m, ir.FunctionType(I64, []), "rw_mono_ns")
        # channels (spec 44)
        self._rw_chan_new = ir.Function(m, ir.FunctionType(I8P, [I64, I64]), "rw_chan_new")
        self._rw_chan_send = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P, I8P]), "rw_chan_send")
        self._rw_chan_recv = ir.Function(m, ir.FunctionType(I8, [I8P, I8P]), "rw_chan_recv")
        self._rw_chan_select = ir.Function(
            m, ir.FunctionType(I64, [I8P.as_pointer(), I64, I8P.as_pointer(), I8P, I8P, I8, I8, I64]),
            "rw_chan_select")
        self._rw_chan_close = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_chan_close")
        self._rw_chan_len = ir.Function(m, ir.FunctionType(I64, [I8P]), "rw_chan_len")
        # Mutex (spec 46)
        self._rw_mutex_new = ir.Function(m, ir.FunctionType(I8P, []), "rw_mutex_new")
        self._rw_mutex_lock = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_mutex_lock")
        self._rw_mutex_unlock = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_mutex_unlock")
        self._rw_mutex_try_lock = ir.Function(m, ir.FunctionType(I8, [I8P]), "rw_mutex_try_lock")
        # RWLock and CondVar (spec 76)
        self._rw_rwlock_new = ir.Function(m, ir.FunctionType(I8P, []), "rw_rwlock_new")
        self._rw_cond_new = ir.Function(m, ir.FunctionType(I8P, []), "rw_cond_new")
        self._rw_cond_wait = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P, I8P]), "rw_cond_wait")
        self._rw_lock_ops = {
            name: ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), f"rw_{name}")
            for name in ("rwlock_lock_read", "rwlock_unlock_read", "rwlock_lock_write",
                         "rwlock_unlock_write", "cond_signal", "cond_broadcast")
        }
        # await_any (spec 45)
        self._rw_await_any = ir.Function(
            m, ir.FunctionType(I64, [RW_LIST_INT_TY.as_pointer()]), "rw_await_any")
        # random numbers (spec 43)
        self._rw_rand_int = ir.Function(m, ir.FunctionType(I64, [I64, I64]), "rw_rand_int")
        self._rw_rand_float = ir.Function(m, ir.FunctionType(F64, []), "rw_rand_float")
        self._rw_rand_seed = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_rand_seed")
        self._rw_rand_bytes = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_rand_bytes")
        # OS API (spec 40)
        self._rw_set_args = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I32, I8P.as_pointer()]), "rw_set_args")
        self._rw_os_args = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_LIST_INT_TY.as_pointer()]), "rw_os_args")
        self._opt_str_ty = llvm_type_of(T.option_of(T.STRING))
        self._rw_os_getenv = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [self._opt_str_ty.as_pointer(), RW_STR_TY]),
            "rw_os_getenv")
        self._rw_os_setenv = ir.Function(
            m, ir.FunctionType(I8, [RW_STR_TY, RW_STR_TY]), "rw_os_setenv")
        self._rw_os_exit = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_os_exit")
        self._rw_os_getcwd = ir.Function(m, ir.FunctionType(RW_STR_TY, []), "rw_os_getcwd")
        # address-based I/O entry points (spec 50)
        self._rw_dial = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY]), "rw_dial")
        self._rw_listen = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY]), "rw_listen")
        self._rw_accept = ir.Function(m, ir.FunctionType(I64, [I64]), "rw_accept")
        self._rw_open = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_open")
        self._rw_local_addr = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_local_addr")
        self._rw_peer_addr = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_peer_addr")
        self._rw_write_all = ir.Function(m, ir.FunctionType(I64, [I64, RW_STR_TY]), "rw_write_all")
        # timeouts (spec 53)
        self._rw_dial_timeout = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY, I64]), "rw_dial_timeout")
        self._rw_set_read_timeout = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I64, I64]), "rw_set_read_timeout")
        self._rw_set_write_timeout = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I64, I64]), "rw_set_write_timeout")
        # socket operations (spec 56)
        self._rw_sock_shutdown = ir.Function(m, ir.FunctionType(I64, [I64, RW_STR_TY]), "rw_sock_shutdown")
        self._rw_set_nodelay = ir.Function(m, ir.FunctionType(I64, [I64, I8]), "rw_set_nodelay")
        self._rw_set_keepalive = ir.Function(m, ir.FunctionType(I64, [I64, I8]), "rw_set_keepalive")
        self._rw_set_backlog = ir.Function(m, ir.FunctionType(I64, [I64, I64]), "rw_set_backlog")
        # signals (spec 57)
        self._rw_signal_wait = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_LIST_INT_TY.as_pointer()]), "rw_signal_wait")
        # bytes and code points (spec 58)
        self._rw_byte_at = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY, I64]), "rw_byte_at")
        self._rw_chr = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_chr")
        self._rw_str_from_byte = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_str_from_byte")
        self._opt_float_ty = llvm_type_of(T.option_of(T.FLOAT))
        self._rw_str_to_float = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [self._opt_float_ty.as_pointer(), RW_STR_TY]), "rw_str_to_float")
        # filesystem (spec 59)
        s_i64 = ir.FunctionType(I64, [RW_STR_TY])
        self._rw_fs_kind = ir.Function(m, ir.FunctionType(RW_STR_TY, [RW_STR_TY]), "rw_fs_kind")
        self._rw_fs_size = ir.Function(m, s_i64, "rw_fs_size")
        self._rw_fs_mtime_ms = ir.Function(m, s_i64, "rw_fs_mtime_ms")
        self._rw_fs_read_dir = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_LIST_INT_TY.as_pointer(), RW_STR_TY]), "rw_fs_read_dir")
        self._rw_fs_rename = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_fs_rename")
        self._rw_fs_remove = ir.Function(m, s_i64, "rw_fs_remove")
        self._rw_fs_mkdir = ir.Function(m, s_i64, "rw_fs_mkdir")
        # child processes (spec 61)
        self._rw_proc_start = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_LIST_INT_TY.as_pointer(), RW_LIST_INT_TY.as_pointer()]),
            "rw_proc_start")
        self._rw_proc_wait = ir.Function(m, ir.FunctionType(I64, [I64]), "rw_proc_wait")
        self._rw_proc_kill = ir.Function(m, ir.FunctionType(I64, [I64, RW_STR_TY]), "rw_proc_kill")
        # assert_eq failures (spec 68)
        self._rw_assert_eq_fail_i64 = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I64, I64, RW_STR_TY]), "rw_assert_eq_fail_i64")
        self._rw_assert_eq_fail_u64 = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I64, I64, RW_STR_TY]), "rw_assert_eq_fail_u64")
        self._rw_assert_eq_fail_f64 = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [F64, F64, RW_STR_TY]), "rw_assert_eq_fail_f64")
        self._rw_assert_eq_fail_bool = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8, I8, RW_STR_TY]), "rw_assert_eq_fail_bool")
        self._rw_assert_eq_fail_str = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_STR_TY, RW_STR_TY, RW_STR_TY]), "rw_assert_eq_fail_str")
        self._rw_assert_eq_fail_repr = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_STR_TY, RW_STR_TY, RW_STR_TY]), "rw_assert_eq_fail_repr")
        # structural == and str() (spec 88)
        self._rw_visiting = ir.Function(m, ir.FunctionType(I8, [I8P, I8P, I8P]), "rw_visiting")
        self._rw_sb_new = ir.Function(m, ir.FunctionType(I8P, []), "rw_sb_new")
        self._rw_sb_add = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P, RW_STR_TY]), "rw_sb_add")
        self._rw_sb_add_quoted = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8P, RW_STR_TY]), "rw_sb_add_quoted")
        self._rw_sb_str = ir.Function(m, ir.FunctionType(RW_STR_TY, [I8P]), "rw_sb_str")
        # Bytes (spec 94)
        self._rw_bytes_at = ir.Function(m, ir.FunctionType(I8, [RW_STR_TY, I64]), "rw_bytes_at")
        self._rw_bytes_repr = ir.Function(m, ir.FunctionType(RW_STR_TY, [RW_STR_TY]), "rw_bytes_repr")
        # format specs (spec 92)
        self._rw_fmt_radix = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64, I8, I64]), "rw_fmt_radix")
        self._rw_fmt_float = ir.Function(m, ir.FunctionType(RW_STR_TY, [F64, I8, I64]), "rw_fmt_float")
        self._rw_fmt_pad = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, I64, I8, RW_STR_TY, I8, I8]), "rw_fmt_pad")
        # datagrams (spec 69)
        self._datagram_ty = llvm_type_of(T.TupleType([T.BYTES, T.STRING]))
        self._rw_recv_from = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [self._datagram_ty.as_pointer(), I64, I64]), "rw_recv_from")
        self._rw_send_to = ir.Function(m, ir.FunctionType(I64, [I64, RW_STR_TY, RW_STR_TY]), "rw_send_to")
        # garbage collector (spec 67)
        self._rw_gc_collect = ir.Function(m, ir.FunctionType(ir.VoidType(), []), "rw_gc_collect")
        self._rw_gc_heap_size = ir.Function(m, ir.FunctionType(I64, []), "rw_gc_heap_size")
        # I/O errors (spec 51)
        self._rw_last_error = ir.Function(m, ir.FunctionType(I64, []), "rw_last_error")
        self._rw_set_last_error = ir.Function(m, ir.FunctionType(ir.VoidType(), [I64]), "rw_set_last_error_i64")
        self._rw_error_name = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_error_name")
        self._rw_error_message = ir.Function(m, ir.FunctionType(RW_STR_TY, [I64]), "rw_error_message")
        self._rw_os_chdir = ir.Function(m, ir.FunctionType(I8, [RW_STR_TY]), "rw_os_chdir")
        # string builtins (spec 28); split/join take the list by pointer.
        s2s = ir.FunctionType(RW_STR_TY, [RW_STR_TY])
        self._rw_str_strip = ir.Function(m, s2s, "rw_str_strip")
        self._rw_str_lstrip = ir.Function(m, s2s, "rw_str_lstrip")
        self._rw_str_rstrip = ir.Function(m, s2s, "rw_str_rstrip")
        self._rw_str_rfind = ir.Function(m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_str_rfind")
        self._rw_str_lower = ir.Function(m, s2s, "rw_str_lower")
        self._rw_str_upper = ir.Function(m, s2s, "rw_str_upper")
        self._rw_str_replace = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, RW_STR_TY, RW_STR_TY]), "rw_str_replace")
        self._rw_str_contains = ir.Function(
            m, ir.FunctionType(I8, [RW_STR_TY, RW_STR_TY]), "rw_str_contains")
        self._rw_str_ends_with = ir.Function(
            m, ir.FunctionType(I8, [RW_STR_TY, RW_STR_TY]), "rw_str_ends_with")
        self._rw_str_split = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [RW_LIST_INT_TY.as_pointer(), RW_STR_TY, RW_STR_TY]),
            "rw_str_split")
        self._rw_str_join = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_LIST_INT_TY.as_pointer(), RW_STR_TY]), "rw_str_join")
        # List[int] ops — pointer-out ABI (see runtime.h for the
        # rationale: 24-byte struct is past arm64's "return in regs"
        # threshold, so we go through stack-allocated buffers).
        list_ptr = RW_LIST_INT_TY.as_pointer()
        self._rw_list_int_new = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr]), "rw_list_int_new")
        self._rw_list_int_push = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, list_ptr, I64]),
            "rw_list_int_push")
        self._rw_list_int_at = ir.Function(
            m, ir.FunctionType(I64, [list_ptr, I64]), "rw_list_int_at")
        self._rw_list_int_len = ir.Function(
            m, ir.FunctionType(I64, [list_ptr]), "rw_list_int_len")
        # Option[int] ops — pointer-out for the output struct, matching
        # the List helpers' calling convention.
        option_ptr = RW_OPTION_INT_TY.as_pointer()
        self._rw_list_int_at_opt = ir.Function(
            m, ir.FunctionType(ir.VoidType(),
                               [option_ptr, list_ptr, I64]),
            "rw_list_int_at_opt")
        # List[T] for non-int T (spec 22): size-generic, element by pointer.
        self._rw_list_new = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr]), "rw_list_new")
        self._rw_list_push = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, list_ptr, I8P, I64]), "rw_list_push")
        self._rw_list_append = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, I8P, I64, I8]), "rw_list_append")
        self._rw_list_at = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8P, list_ptr, I64, I64]), "rw_list_at")
        # Dict[K, V] (spec 31): keys and values by pointer.
        self._rw_dict_new = ir.Function(m, ir.FunctionType(I8P, [I64, I64]), "rw_dict_new")
        self._rw_dict_new_keyed = ir.Function(m, ir.FunctionType(I8P, [I64, I8P, I8P, I64]), "rw_dict_new_keyed")
        self._rw_dict_missing = ir.Function(m, ir.FunctionType(ir.VoidType(), [RW_STR_TY]), "rw_dict_missing")
        self._rw_hash_int = ir.Function(m, ir.FunctionType(I64, [I64, I64]), "rw_hash_int")
        self._rw_hash_str = ir.Function(m, ir.FunctionType(I64, [I64, RW_STR_TY]), "rw_hash_str")
        self._rw_dict_set = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8P, I8P, I8P]), "rw_dict_set")
        self._rw_dict_get = ir.Function(m, ir.FunctionType(I8, [I8P, I8P, I8P]), "rw_dict_get")
        self._rw_dict_at = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8P, I8P, I8P]), "rw_dict_at")
        self._rw_dict_has = ir.Function(m, ir.FunctionType(I8, [I8P, I8P]), "rw_dict_has")
        self._rw_dict_remove = ir.Function(m, ir.FunctionType(I8, [I8P, I8P]), "rw_dict_remove")
        self._rw_dict_len = ir.Function(m, ir.FunctionType(I64, [I8P]), "rw_dict_len")
        self._rw_dict_keys = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, I8P]), "rw_dict_keys")
        self._rw_dict_values = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, I8P]), "rw_dict_values")
        # Indexing and slicing (spec 29). RW_SLICE_NONE marks a missing bound.
        self._rw_str_index = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, I64]), "rw_str_index")
        self._rw_str_slice_py = ir.Function(
            m, ir.FunctionType(RW_STR_TY, [RW_STR_TY, I64, I64]), "rw_str_slice_py")
        self._rw_list_slice = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [list_ptr, list_ptr, I64, I64, I64]), "rw_list_slice")
        self._rw_str_to_int = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [option_ptr, RW_STR_TY]), "rw_str_to_int")
        # TCP open ops (runtime/net/tcp.c)
        self._rw_tcp_listen = ir.Function(
            m, ir.FunctionType(I64, [I64]), "rw_tcp_listen")
        self._rw_tcp_accept = ir.Function(
            m, ir.FunctionType(I64, [I64]), "rw_tcp_accept")
        # Generic fd I/O (runtime/io.c)
        self._rw_read = ir.Function(
            m, ir.FunctionType(ir.VoidType(),
                               [RW_STR_TY.as_pointer(), I64, I64]),
            "rw_read")
        self._rw_write = ir.Function(
            m, ir.FunctionType(I64, [I64, RW_STR_TY]), "rw_write")
        self._rw_close = ir.Function(
            m, ir.FunctionType(I64, [I64]), "rw_close")
        self._rw_file_open = ir.Function(
            m, ir.FunctionType(I64, [RW_STR_TY, RW_STR_TY]), "rw_file_open")
        # math intrinsics (lowered by clang; no -lm / runtime link needed)
        self._llvm_sqrt = m.declare_intrinsic("llvm.sqrt", [F64])
        self._llvm_floor = m.declare_intrinsic("llvm.floor", [F64])
        self._llvm_ceil = m.declare_intrinsic("llvm.ceil", [F64])
        self._llvm_exp = m.declare_intrinsic("llvm.exp", [F64])
        self._llvm_log = m.declare_intrinsic("llvm.log", [F64])
        self._llvm_sin = m.declare_intrinsic("llvm.sin", [F64])
        self._llvm_cos = m.declare_intrinsic("llvm.cos", [F64])
        self._llvm_fabs = m.declare_intrinsic("llvm.fabs", [F64])
        self._llvm_pow = m.declare_intrinsic("llvm.pow", [F64])  # double (double, double)
        # lifecycle
        self._rw_init = ir.Function(m, ir.FunctionType(ir.VoidType(), []), "rw_init")
        self._rw_shutdown = ir.Function(m, ir.FunctionType(ir.VoidType(), []), "rw_shutdown")
        # Records and spawn argument blocks live on the GC heap (spec 67).
        self._malloc = ir.Function(m, ir.FunctionType(I8P, [I64]), "rw_gc_alloc")
        self._free = ir.Function(m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_gc_free")
        # spawn / await: declared lazily as needed
        self._spawn_funcs: Dict[str, ir.Function] = {}
        self._await_funcs: Dict[str, ir.Function] = {}
        # One per spawned function, and one per spawned Callable type (spec 86).
        self._trampolines: Dict[object, ir.Function] = {}
        # Preemption at safe points (spec 23): a counter of pending requests
        # owned by the runtime, and the slow path that yields.
        self._rw_preempt_flag = ir.GlobalVariable(m, I32, "rw_preempt_flag")
        self._rw_safepoint = ir.Function(m, ir.FunctionType(ir.VoidType(), []), "rw_safepoint")
        # Drop a Future without awaiting it (spec 19).
        self._rw_detach = ir.Function(
            m, ir.FunctionType(ir.VoidType(), [I8P]), "rw_detach")

    def _decl_spawn(self, ret_ty: T.Type) -> ir.Function:
        ret_ty = _spawn_slot(ret_ty)
        key = repr(ret_ty)
        if key in self._spawn_funcs:
            return self._spawn_funcs[key]
        if ret_ty is T.INT:
            name, ret_llvm = "rw_spawn_i64", I64
        elif ret_ty is T.FLOAT:
            name, ret_llvm = "rw_spawn_f64", F64
        elif ret_ty is T.BOOL:
            name, ret_llvm = "rw_spawn_bool", I8
        elif ret_ty is T.STRING:
            name, ret_llvm = "rw_spawn_str", RW_STR_TY
        elif ret_ty is T.VOID:
            name, ret_llvm = "rw_spawn_void", ir.VoidType()
        else:
            raise RuntimeError(f"cannot spawn function returning {ret_ty}")
        # trampoline fn signature: ret_llvm (i8*)
        tramp_ty = ir.FunctionType(ret_llvm, [I8P]).as_pointer()
        fty = ir.FunctionType(I8P, [tramp_ty, I8P])
        fn = ir.Function(self.mod, fty, name)
        self._spawn_funcs[key] = fn
        return fn

    def _decl_await(self, ret_ty: T.Type) -> ir.Function:
        ret_ty = _spawn_slot(ret_ty)
        key = repr(ret_ty)
        if key in self._await_funcs:
            return self._await_funcs[key]
        if ret_ty is T.INT:
            name, ret_llvm = "rw_await_i64", I64
        elif ret_ty is T.FLOAT:
            name, ret_llvm = "rw_await_f64", F64
        elif ret_ty is T.BOOL:
            name, ret_llvm = "rw_await_bool", I8
        elif ret_ty is T.STRING:
            name, ret_llvm = "rw_await_str", RW_STR_TY
        elif ret_ty is T.VOID:
            name, ret_llvm = "rw_await_void", ir.VoidType()
        else:
            raise RuntimeError(f"cannot await Future[{ret_ty}]")
        fty = ir.FunctionType(ret_llvm, [I8P])
        fn = ir.Function(self.mod, fty, name)
        self._await_funcs[key] = fn
        return fn

    # ---------- entry ----------
    def generate(self) -> ir.Module:
        # The functions of every module. A generic one is compiled once for
        # each set of types it is used with (spec 108).
        functions: List[FuncKey] = [
            (mod_name, ast_fn.name) for mod_name, mod in self._all_modules
            for ast_fn in mod.functions if not ast_fn.type_params
        ] + self.sema.instances
        # First pass: declare LLVM function symbols.
        for key in functions:
            self.funcs[key]
        # Second pass: emit bodies.
        self._emit_bodies(functions)

        if self._cell is not None:
            # A library with one entry point, next to those of other cells.
            self._hide_all_but([(None, self._cell.name)])
            return self.mod
        if self._freestanding:
            self._finish_freestanding(functions)
            return self.mod
        # Synthesize the real C @main.
        self._emit_c_main()
        return self.mod

    def _finish_freestanding(self, functions: List[FuncKey]) -> None:
        self._hide_all_but([key for key in functions if self.sema.functions[key].node.exported])
        add_support(self.mod)
        paths = self.program.paths
        check_references(self.mod, {
            self.funcs[key].name: (key[1], paths[self.program.root_name if key[0] is None else key[0]],
                                   self.sema.functions[key].node.line, self.sema.functions[key].node.col)
            for key in functions})

    def generate_module(self, name: Optional[str]) -> ir.Module:
        """Only the functions of one module, and its own copies of the generic
        ones that it uses (spec 126). Those of other modules are declared."""
        functions = [(name, fn.name) for fn in dict(self._all_modules)[name].functions if not fn.type_params]
        self._emit_bodies(functions)
        instances = set(self.sema.instances)
        emitted: set = set()
        while more := [key for key in self.funcs if key in instances and key not in emitted]:
            emitted.update(more)
            self._emit_bodies(more)
        self._hide_all_but(functions)
        if name is None:
            self._emit_c_main()
        return self.mod

    def _declare_function(self, key: FuncKey) -> ir.Function:
        sig = self.sema.functions[key]
        fty = ir.FunctionType(llvm_type_of(sig.return_type), [llvm_type_of(pt) for _, pt in sig.params])
        if sig.node.extern_symbol is not None:
            return self._declare_extern(sig.node.extern_symbol, fty, sig)
        fn = ir.Function(self.mod, fty, self._symbol(key))
        for i, (pname, _) in enumerate(sig.params):
            fn.args[i].name = pname
        return fn

    def _emit_bodies(self, functions: List[FuncKey]) -> None:
        for key in functions:
            node = self.sema.functions[key].node
            if node.asm is not None:
                assembly.emit(self.funcs[key], self.sema.functions[key], self._arch)
            elif not node.declared_only:
                self._emit_function(key, node)
        # Closure bodies (spec 71), including closures created inside them.
        while self._pending_closures:
            self._emit_closure(self._pending_closures.pop(0))

    def _hide_all_but(self, functions: List[FuncKey]) -> None:
        """Let the other functions be in several object files."""
        visible = {id(self.funcs[key]) for key in functions}
        for fn in self.mod.functions:
            if not fn.is_declaration and id(fn) not in visible:
                fn.linkage = "internal"

    def _cell_slot(self, slot: int, ty: T.Type, b: ir.IRBuilder) -> ir.Value:
        """Where a variable lives between cells (spec 124)."""
        fn = self.mod.globals.get("rw_repl_slot") or ir.Function(
            self.mod, ir.FunctionType(I8P, [I64, I64]), "rw_repl_slot")
        llty = llvm_type_of(ty)
        return b.bitcast(b.call(fn, [ir.Constant(I64, slot), self._sizeof(llty, b)]), llty.as_pointer())

    def _enter_cell(self, ctx: "FunctionCtx") -> None:
        assert self._cell is not None
        for name, slot in self._cell.load.items():
            place = self._cell_slot(slot, self._cell.before[name], ctx.builder)
            local = ctx.locals[name] = ctx.alloca(place.type.pointee, name=name)
            ctx.builder.store(ctx.builder.load(place), local)

    def _leave_cell(self, ctx: "FunctionCtx") -> None:
        """Keep the variables: only here, so a cell that panics changes none."""
        assert self._cell is not None
        for name, slot in self._cell.store.items():
            place = self._cell_slot(slot, self._cell.after[name], ctx.builder)
            ctx.builder.store(ctx.builder.load(ctx.locals[name]), place)

    def _declare_extern(self, symbol: str, fty: ir.FunctionType, sig) -> ir.Function:
        """`declare` a C function (spec 81). Sema has checked that every
        declaration of one symbol has the same signature. Integers narrower
        than 32 bits and bools carry signext / zeroext as arguments, so the
        C ABI's promotion to int is done by the caller."""
        if symbol in self.mod.globals:
            return self.mod.get_global(symbol)
        fn = ir.Function(self.mod, fty, symbol)

        def ext(t: T.Type) -> Optional[str]:
            if t is T.BOOL:
                return "zeroext"
            if isinstance(t, T.IntType) and t.bits < 32:
                return "signext" if t.signed else "zeroext"
            return None
        for i, (pname, pt) in enumerate(sig.params):
            fn.args[i].name = pname
            if ext(pt):
                fn.args[i].add_attribute(ext(pt))
        # No attribute on the result: AAPCS64 (Linux arm64) leaves the upper
        # bits of a narrow result unspecified, so the caller must extend it.
        # Other ABIs let a caller in C rely on them, so a function of ours
        # does extend it (spec 130).
        if sig.node.exported and ext(sig.return_type):
            fn.return_value.add_attribute(ext(sig.return_type))
        return fn

    # ---------- C main shim ----------
    def _emit_c_main(self) -> None:
        fty = ir.FunctionType(I32, [I32, I8P.as_pointer()])
        main = ir.Function(self.mod, fty, "main")
        bb = main.append_basic_block("entry")
        b = ir.IRBuilder(bb)
        b.call(self._rw_set_args, list(main.args))  # for os_args() (spec 40)
        b.call(self._rw_init, [])
        r = b.call(self.funcs[(None, "main")], [])
        b.call(self._rw_shutdown, [])
        r32 = b.trunc(r, I32)
        b.ret(r32)

    # ---------- per-function ----------
    def _emit_function(self, key: FuncKey, ast_fn: A.FuncDef) -> None:
        fn = self.funcs[key]
        entry = fn.append_basic_block("entry")
        b = ir.IRBuilder(entry)
        # Allocate locals for each parameter; copy in.
        locals_: Dict[str, ir.AllocaInstr] = {}
        sig = self.sema.functions[key]
        for (pname, pty), llvm_arg in zip(sig.params, fn.args):
            slot = b.alloca(llvm_type_of(pty), name=pname)
            b.store(llvm_arg, slot)
            locals_[pname] = slot

        ctx = FunctionCtx(builder=b, function=fn, locals=locals_,
                          return_ty=sig.return_type, gen=self, func_key=key)
        if self._debug is not None:
            self._debug.enter_function(ctx, ast_fn)
            for i, (pname, pty) in enumerate(sig.params, 1):
                self._debug.declare(ctx, pname, pty, locals_[pname], i)
        self._emit_safepoint(ctx)
        is_cell = self._cell is not None and key == (None, self._cell.name)
        if is_cell:
            self._enter_cell(ctx)
        self._emit_block(ast_fn.body, ctx)

        # If the block didn't terminate, add a synthetic terminator (for void) or unreachable.
        if not ctx.builder.block.is_terminated:
            self._emit_cleanups(ctx, 0)
            if is_cell:
                self._leave_cell(ctx)
            if sig.return_type is T.VOID:
                ctx.builder.ret_void()
            else:
                ctx.builder.unreachable()

    def _emit_show(self, ty: T.Type, v: ir.Value, b: ir.IRBuilder) -> None:
        """Print the value of an expression in `rwc repl`, like an element of a list."""
        if ty is T.VOID:
            return
        if T.not_printable(ty) is not None:
            text = self._emit_string_literal(f"<{ty}>", b)
        else:
            sb = b.call(self._rw_sb_new, [])
            self._emit_fmt(b, ty, v, sb, ir.Constant(I8P, None))
            text = b.call(self._rw_sb_str, [sb])
        b.call(self._rw_print_str, [text])

    # ---------- statements ----------
    def _emit_block(self, stmts: List[A.Stmt], ctx: "FunctionCtx") -> None:
        with self._debug.block(ctx, stmts) if self._debug is not None else nullcontext():
            for s in stmts:
                if ctx.builder.block.is_terminated:
                    break
                if self._debug is not None:
                    self._debug.locate(ctx, s)
                self._emit_stmt(s, ctx)

    def _emit_located_expr(self, expr: A.Expr, ctx: "FunctionCtx") -> ir.Value:
        """What _emit_expr is with debug information."""
        assert self._debug is not None
        outer = ctx.builder.debug_metadata
        self._debug.locate(ctx, expr)
        value = IRGen._emit_expr(self, expr, ctx)
        ctx.builder.debug_metadata = outer
        return value

    def _declare_local(self, ctx: "FunctionCtx", name: str, ty: T.Type) -> ir.AllocaInstr:
        """A slot for a local that the current statement declares."""
        slot = ctx.locals[name] = ctx.alloca(llvm_type_of(ty), name=name)
        if self._debug is not None:
            self._debug.declare(ctx, name, ty, slot)
        return slot

    def _emit_stmt(self, stmt: A.Stmt, ctx: "FunctionCtx") -> None:
        b = ctx.builder
        if isinstance(stmt, A.LocalFunc):
            info = self.sema.closures[id(stmt)]
            closure = self._make_closure(info, ctx)
            b.store(closure, self._declare_local(ctx, stmt.func.name, info.type))
            return
        if isinstance(stmt, A.VarDecl):
            ty = self.sema.decl_types[id(stmt)]
            val = self._emit_expr(stmt.value, ctx)
            b.store(val, self._declare_local(ctx, stmt.name, ty))
            return
        if isinstance(stmt, A.Assign):
            decl_ty = self.sema.decl_types.get(id(stmt))
            if decl_ty is not None:
                # This assignment declares the variable (spec 32).
                self._declare_local(ctx, stmt.name, decl_ty)
            slot = ctx.locals[stmt.name]
            val = self._emit_expr(stmt.value, ctx)
            b.store(val, slot)
            return
        if isinstance(stmt, A.CompAppend):
            self._emit_comp_append(stmt, ctx)
            return
        if isinstance(stmt, A.ForEach):
            self._emit_foreach(stmt, ctx)
            return
        if isinstance(stmt, A.ValueMatch):
            self._emit_value_match(stmt, ctx)
            return
        if isinstance(stmt, A.Yield):
            v = self._emit_expr(stmt.value, ctx)
            if self.sema.expr_types[id(stmt.value)] is not T.VOID:
                b.store(v, ctx.value_slots[-1])
            return
        if isinstance(stmt, A.SelectStmt):
            self._emit_select(stmt, ctx)
            return
        if isinstance(stmt, A.TupleAssign):
            v = self._emit_expr(stmt.value, ctx)
            for i, name in enumerate(stmt.names):
                if name == "_":
                    continue
                decl = self.sema.unpack_decls.get((id(stmt), i))
                if decl is not None:
                    self._declare_local(ctx, name, decl)
                b.store(b.extract_value(v, i), ctx.locals[name])
            return
        if isinstance(stmt, A.IndexAssign):
            dt = self.sema.expr_types[id(stmt.obj)]
            assert isinstance(dt, T.DictType)
            d = self._emit_expr(stmt.obj, ctx)
            key = self._spill(ctx, self._emit_expr(stmt.index, ctx), dt.key)
            val = self._spill(ctx, self._emit_expr(stmt.value, ctx), dt.value)
            b.call(self._rw_dict_set, [d, key, val])
            return
        if isinstance(stmt, A.FieldAssign):
            obj_ty = self.sema.expr_types[id(stmt.obj)]
            assert isinstance(obj_ty, T.ClassType)
            ptr = self._field_ptr(self._emit_expr(stmt.obj, ctx), obj_ty, stmt.field, b)
            b.store(self._emit_expr(stmt.value, ctx), ptr)
            return
        if isinstance(stmt, A.ExprStmt):
            val = self._emit_expr(stmt.expr, ctx)
            if isinstance(stmt.expr, A.SpawnExpr):
                # The Future is discarded, so nobody will await it: detach
                # the fiber so it is freed when it finishes (spec 19).
                b.call(self._rw_detach, [val])
            elif stmt.show and not ctx.builder.block.is_terminated:
                self._emit_show(self.sema.expr_types[id(stmt.expr)], val, ctx.builder)
            return
        if isinstance(stmt, A.Return):
            if stmt.value is None:
                self._emit_cleanups(ctx, 0)
                b.ret_void()
            else:
                v = self._emit_expr(stmt.value, ctx)  # before the cleanups run
                self._emit_cleanups(ctx, 0)
                b.ret(v)
            return
        if isinstance(stmt, A.Defer):
            ctx.cleanups.append(("defer", stmt.stmt, len(ctx.loop_stack)))
            return
        if isinstance(stmt, A.With):
            self._emit_with(stmt, ctx)
            return
        if isinstance(stmt, A.If):
            cond_i8 = self._emit_expr(stmt.cond, ctx)
            cond_i1 = b.icmp_unsigned("!=", cond_i8, ir.Constant(I8, 0))
            then_bb = ctx.function.append_basic_block("then")
            else_bb = ctx.function.append_basic_block("else")
            end_bb = ctx.function.append_basic_block("endif")
            b.cbranch(cond_i1, then_bb, else_bb)
            # then
            b.position_at_end(then_bb)
            self._emit_block(stmt.then_body, ctx)
            if not b.block.is_terminated:
                b.branch(end_bb)
            # else
            b.position_at_end(else_bb)
            self._emit_block(stmt.else_body, ctx)
            if not b.block.is_terminated:
                b.branch(end_bb)
            # end
            b.position_at_end(end_bb)
            return
        if isinstance(stmt, A.While):
            cond_bb = ctx.function.append_basic_block("while.cond")
            body_bb = ctx.function.append_basic_block("while.body")
            # `continue` and the end of the body go to the update step, if any.
            update_bb = ctx.function.append_basic_block("while.update") if stmt.update else cond_bb
            end_bb = ctx.function.append_basic_block("while.end")
            b.branch(cond_bb)
            b.position_at_end(cond_bb)
            # Every iteration (including `continue`) passes the loop head.
            self._emit_safepoint(ctx)
            cond_i8 = self._emit_expr(stmt.cond, ctx)
            cond_i1 = b.icmp_unsigned("!=", cond_i8, ir.Constant(I8, 0))
            b.cbranch(cond_i1, body_bb, end_bb)
            b.position_at_end(body_bb)
            ctx.loop_stack.append((update_bb, end_bb))
            self._emit_block(stmt.body, ctx)
            ctx.loop_stack.pop()
            if not b.block.is_terminated:
                b.branch(update_bb)
            if stmt.update:
                b.position_at_end(update_bb)
                self._emit_block(stmt.update, ctx)
                if not b.block.is_terminated:
                    b.branch(cond_bb)
            b.position_at_end(end_bb)
            return
        if isinstance(stmt, A.Break):
            self._emit_cleanups(ctx, len(ctx.loop_stack))
            b.branch(ctx.loop_stack[-1][1])
            return
        if isinstance(stmt, A.Continue):
            self._emit_cleanups(ctx, len(ctx.loop_stack))
            b.branch(ctx.loop_stack[-1][0])
            return
        if isinstance(stmt, A.Assert):
            cond_i8 = self._emit_expr(stmt.cond, ctx)
            cond_i1 = b.icmp_unsigned("!=", cond_i8, ir.Constant(I8, 0))
            success_bb = ctx.function.append_basic_block("assert.ok")
            fail_bb = ctx.function.append_basic_block("assert.fail")
            b.cbranch(cond_i1, success_bb, fail_bb)
            b.position_at_end(fail_bb)
            if stmt.msg is not None:
                msg_val = self._emit_expr(stmt.msg, ctx)
            else:
                msg_val = self._emit_string_literal("assertion failed", b)
            b.call(self._rw_panic, [msg_val])
            b.unreachable()
            b.position_at_end(success_bb)
            return
        if isinstance(stmt, A.MatchStmt):
            v = self._emit_expr(stmt.target, ctx)
            target_ty = self.sema.expr_types[id(stmt.target)]
            tag = b.extract_value(v, 0)
            arm1_bb = ctx.function.append_basic_block("match.arm1")
            arm0_bb = ctx.function.append_basic_block("match.arm0")
            end_bb = ctx.function.append_basic_block("match.end")
            # tag == 1 -> arm1, default (tag == 0) -> arm0.
            sw = b.switch(tag, arm0_bb)
            sw.add_case(ir.Constant(I64, 1), arm1_bb)
            # Payloads (spec 30): Option {tag, value}; Result {tag, ok, err}.
            b.position_at_end(arm1_bb)
            if stmt.style == "option":
                assert isinstance(target_ty, T.OptionType)
                self._emit_arm(stmt.some_var, stmt.some_block, b.extract_value(v, 1),
                               target_ty.inner, ctx, end_bb)
                b.position_at_end(arm0_bb)
                self._emit_arm(None, stmt.none_block, None, None, ctx, end_bb)
            else:  # "result"
                assert isinstance(target_ty, T.ResultType)
                self._emit_arm(stmt.ok_var, stmt.ok_block, b.extract_value(v, 1),
                               target_ty.ok, ctx, end_bb)
                b.position_at_end(arm0_bb)
                self._emit_arm(stmt.err_var, stmt.err_block, b.extract_value(v, 2),
                               target_ty.err, ctx, end_bb)
            b.position_at_end(end_bb)
            return
        raise RuntimeError(f"unsupported stmt: {type(stmt).__name__}")

    def _emit_cleanup(self, entry, ctx: "FunctionCtx") -> None:
        kind, payload, _ = entry
        b = ctx.builder
        if kind == "defer":
            self._emit_stmt(payload, ctx)
            return
        value, rtype = payload
        if rtype is T.MUTEX:
            b.call(self._rw_mutex_unlock, [value])
        else:
            b.call(self.funcs[rtype.methods["close"]], [value])

    def _emit_cleanups(self, ctx: "FunctionCtx", min_depth: int) -> None:
        """Emit, innermost first, the pending cleanups pushed at loop depth
        >= min_depth (0 = all of them, for a return). They stay on the stack:
        other paths still need them."""
        for entry in reversed(ctx.cleanups):
            if entry[2] >= min_depth:
                self._emit_cleanup(entry, ctx)

    def _emit_with(self, stmt: A.With, ctx: "FunctionCtx") -> None:
        b = ctx.builder
        rtype = self.sema.with_types[id(stmt)]
        value = self._emit_expr(stmt.expr, ctx)
        if rtype is T.MUTEX:
            b.call(self._rw_mutex_lock, [value])
        saved = None
        if stmt.var is not None:
            slot = ctx.alloca(llvm_type_of(rtype), name=stmt.var)
            b.store(value, slot)
            saved = ctx.locals.get(stmt.var)
            ctx.locals[stmt.var] = slot
            ctx.bound.append((stmt.var, rtype, slot))
        entry = ("with", (value, rtype), len(ctx.loop_stack))
        ctx.cleanups.append(entry)
        self._emit_block(stmt.body, ctx)
        ctx.cleanups.pop()
        if not b.block.is_terminated:
            self._emit_cleanup(entry, ctx)
        if stmt.var is not None:
            if saved is None:
                ctx.locals.pop(stmt.var, None)
            else:
                ctx.locals[stmt.var] = saved

    def _emit_value_match(self, stmt: A.ValueMatch, ctx: "FunctionCtx") -> None:
        """Test arms in order; the first whose pattern equals the value runs
        (spec 38). A catch-all arm always matches."""
        b = ctx.builder
        tt = self.sema.expr_types[id(stmt.target)]
        v = self._emit_expr(stmt.target, ctx)
        end_bb = ctx.function.append_basic_block("vmatch.end")
        for arm in stmt.arms:
            body_bb = ctx.function.append_basic_block("vmatch.arm")
            next_bb = ctx.function.append_basic_block("vmatch.next")
            binds: List[Tuple[str, ir.Value, T.Type]] = []
            if arm.tuple_pats:
                # Try the alternatives in order. Names are bound only when there
                # is just one, so their values dominate the arm's body.
                for tp in arm.tuple_pats:
                    alt_bb = ctx.function.append_basic_block("vmatch.alt")
                    self._emit_pattern(tp, v, tt, alt_bb, binds, ctx)
                    b.branch(body_bb)
                    b.position_at_end(alt_bb)
                b.branch(next_bb)
            elif arm.patterns:
                hit = None
                for p in arm.patterns:
                    pv = self._emit_expr(p, ctx)
                    if tt is T.STRING:
                        eq = b.icmp_unsigned("!=", b.call(self._rw_str_eq, [v, pv]), ir.Constant(I8, 0))
                    else:
                        eq = b.icmp_unsigned("==", v, pv)
                    hit = eq if hit is None else b.or_(hit, eq)
                b.cbranch(hit, body_bb, next_bb)
            else:
                b.branch(body_bb)
            b.position_at_end(body_bb)
            if arm.bind is not None:
                binds.append((arm.bind, v, tt))
            saved = []
            for name, val, ty in binds:
                slot = ctx.alloca(llvm_type_of(ty), name=name)
                b.store(val, slot)
                saved.append((name, ctx.locals.get(name)))
                ctx.locals[name] = slot
                ctx.bound.append((name, ty, slot))
            self._emit_block(arm.body, ctx)
            for name, old in saved:
                if old is None:
                    ctx.locals.pop(name, None)
                else:
                    ctx.locals[name] = old
            if not b.block.is_terminated:
                b.branch(end_bb)
            b.position_at_end(next_bb)
        b.branch(end_bb)  # no arm matched
        b.position_at_end(end_bb)

    def _emit_pattern(self, p: Union[A.Expr, A.TuplePattern, A.CtorPattern], v: ir.Value, ty: T.Type,
                      fail_bb: ir.Block, binds: List[Tuple[str, ir.Value, T.Type]],
                      ctx: "FunctionCtx") -> None:
        """Branch to `fail_bb` unless `v` matches `p`, and collect the values
        its names bind (specs 74 and 87). Each test branches at once: a
        payload may only be read after its tag matched."""
        b = ctx.builder

        def require(cond: ir.Value) -> None:
            ok_bb = ctx.function.append_basic_block("pat.ok")
            b.cbranch(cond, ok_bb, fail_bb)
            b.position_at_end(ok_bb)

        if isinstance(p, A.Name):
            if p.name != "_":
                binds.append((p.name, v, ty))
            return
        if isinstance(p, A.TuplePattern):
            assert isinstance(ty, T.TupleType)
            for i, (e, et) in enumerate(zip(p.elems, ty.elems, strict=True)):
                self._emit_pattern(e, b.extract_value(v, i), et, fail_bb, binds, ctx)
            return
        variant = self.sema.variant_refs.get(id(p))
        if variant is not None:
            _, idx = variant
            require(b.icmp_unsigned("==", b.extract_value(v, 0), ir.Constant(I64, idx)))
            args = p.args if isinstance(p, A.CtorPattern) else []
            if isinstance(ty, T.EnumType):
                if all(isinstance(a, A.Name) and a.name == "_" for a in args):
                    return
                box = b.bitcast(b.extract_value(v, 1), self._payload_type(ty, idx).as_pointer())
                for i, (a, at) in enumerate(zip(args, ty.payloads[idx], strict=True)):
                    av = b.load(b.gep(box, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
                    self._emit_pattern(a, av, at, fail_bb, binds, ctx)
            elif args:
                # Option {tag, value}; Result {tag, ok, err} (spec 30).
                if isinstance(ty, T.OptionType):
                    slot, at = 1, ty.inner
                else:
                    assert isinstance(ty, T.ResultType)
                    slot, at = (1, ty.ok) if idx == 1 else (2, ty.err)
                self._emit_pattern(args[0], b.extract_value(v, slot), at, fail_bb, binds, ctx)
            return
        pv = self._emit_expr(p, ctx)
        if ty is T.STRING:
            require(b.icmp_unsigned("!=", b.call(self._rw_str_eq, [v, pv]), ir.Constant(I8, 0)))
        else:
            require(b.icmp_signed("==", v, pv))

    def _emit_select(self, stmt: A.SelectStmt, ctx: "FunctionCtx") -> None:
        """Hand every channel and a slot per case (to receive into, or with the
        value to send) to rw_chan_select, then run the arm whose index it
        returns (-1: the default arm, -2: the timeout)."""
        b = ctx.builder
        cases = [a for a in stmt.arms if a.chan is not None]
        default = next((a for a in stmt.arms if a.is_default), None)
        timeout = None
        n = len(cases)
        chs = ctx.alloca(ir.ArrayType(I8P, n))
        outs = ctx.alloca(ir.ArrayType(I8P, n))
        oks = ctx.alloca(ir.ArrayType(I8, n))
        sends = ctx.alloca(ir.ArrayType(I8, n))
        b.store(ir.Constant(ir.ArrayType(I8, n), [int(a.value is not None) for a in cases]), sends)
        zero = ir.Constant(I32, 0)
        slots = []
        for arm in stmt.arms:   # operands are evaluated in source order
            if arm.timeout is not None:
                timeout = (arm, self._emit_expr(arm.timeout, ctx))
            if arm.chan is None:
                continue
            i = len(slots)
            ct = self.sema.expr_types[id(arm.chan)]
            assert isinstance(ct, T.ChannelType)
            idx = ir.Constant(I32, i)
            b.store(self._emit_expr(arm.chan, ctx), b.gep(chs, [zero, idx]))
            slot = ctx.alloca(llvm_type_of(ct.elem))
            b.store(ir.Constant(llvm_type_of(ct.elem), None) if arm.value is None
                    else self._emit_expr(arm.value, ctx), slot)
            b.store(b.bitcast(slot, I8P), b.gep(outs, [zero, idx]))
            slots.append((slot, ct))
        won = b.call(self._rw_chan_select, [
            b.gep(chs, [zero, zero]), ir.Constant(I64, n), b.gep(outs, [zero, zero]),
            b.gep(oks, [zero, zero]), b.gep(sends, [zero, zero]), ir.Constant(I8, 1 if default else 0),
            ir.Constant(I8, 1 if timeout else 0), timeout[1] if timeout else ir.Constant(I64, 0),
        ])
        end_bb = ctx.function.append_basic_block("select.end")
        default_bb = ctx.function.append_basic_block("select.default")
        sw = b.switch(won, default_bb)
        for i, (arm, (slot, ct)) in enumerate(zip(cases, slots, strict=True)):
            bb = ctx.function.append_basic_block("select.case")
            sw.add_case(ir.Constant(I64, i), bb)
            b.position_at_end(bb)
            if arm.value is not None:
                self._emit_arm(None, arm.body, None, None, ctx, end_bb)
                continue
            ok = b.load(b.gep(oks, [zero, ir.Constant(I32, i)]))
            opt_ty = T.option_of(ct.elem)
            opt = ir.Constant(llvm_type_of(opt_ty), None)
            opt = b.insert_value(opt, b.zext(ok, I64), 0)
            opt = b.insert_value(opt, b.load(slot), 1)
            self._emit_arm(arm.bind, arm.body, opt, opt_ty, ctx, end_bb)
        if timeout is not None:
            bb = ctx.function.append_basic_block("select.timeout")
            sw.add_case(ir.Constant(I64, -2), bb)
            b.position_at_end(bb)
            self._emit_arm(None, timeout[0].body, None, None, ctx, end_bb)
        b.position_at_end(default_bb)
        if default is not None:
            self._emit_arm(None, default.body, None, None, ctx, end_bb)
        else:
            b.unreachable()
        b.position_at_end(end_bb)

    def _emit_arm(self, var_name, block, payload, payload_ty, ctx, end_bb):
        """Emit one match arm. var_name=None means no payload binding."""
        b = ctx.builder
        if var_name is not None:
            slot = ctx.alloca(llvm_type_of(payload_ty), name=var_name)
            b.store(payload, slot)
            saved = ctx.locals.get(var_name)
            ctx.locals[var_name] = slot
            ctx.bound.append((var_name, payload_ty, slot))
            self._emit_block(block, ctx)
            if saved is not None:
                ctx.locals[var_name] = saved
            else:
                ctx.locals.pop(var_name, None)
        else:
            self._emit_block(block, ctx)
        if not b.block.is_terminated:
            b.branch(end_bb)

    # ---------- expressions ----------
    def _field_ptr(
        self, obj: ir.Value, cls: T.ClassType, field: str, b: ir.IRBuilder
    ) -> ir.Value:
        """Pointer to `field` inside the record `obj` (an i8*)."""
        idx = cls.field_index(field)
        assert idx is not None
        rec = b.bitcast(obj, record_struct_type(cls).as_pointer())
        return b.gep(rec, [ir.Constant(I32, 0), ir.Constant(I32, idx)])

    def _emit_constructor(self, call: A.Call, cls: T.ClassType, ctx: "FunctionCtx") -> ir.Value:
        """malloc a record and store each field (spec 20)."""
        b = ctx.builder
        values = [self._emit_expr(a, ctx) for a in call.args]
        rec_ptr_ty = record_struct_type(cls).as_pointer()
        # sizeof via the GEP-on-null idiom (as in _emit_spawn).
        size = b.ptrtoint(b.gep(ir.Constant(rec_ptr_ty, None), [ir.Constant(I32, 1)]), I64)
        size = b.select(b.icmp_unsigned(">", size, ir.Constant(I64, 0)), size, ir.Constant(I64, 1))
        raw = b.call(self._malloc, [size])
        rec = b.bitcast(raw, rec_ptr_ty)
        for i, v in enumerate(values):
            b.store(v, b.gep(rec, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
        return raw

    def _emit_variant(self, ty: T.Type, idx: int, values: List[ir.Value], b: ir.IRBuilder) -> ir.Value:
        """A value of an enum with payloads: {index, box of the values}, with
        a null box when the variant carries nothing (spec 87)."""
        assert isinstance(ty, T.EnumType)
        out = ir.Constant.literal_struct([ir.Constant(I64, idx), ir.Constant(I8P, None)])
        if not values:
            return out
        box_ty = self._payload_type(ty, idx)
        raw = b.call(self._malloc, [self._sizeof(box_ty, b)])
        box = b.bitcast(raw, box_ty.as_pointer())
        for i, v in enumerate(values):
            b.store(v, b.gep(box, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
        return b.insert_value(out, raw, 1)

    @staticmethod
    def _payload_type(ty: T.EnumType, idx: int) -> ir.LiteralStructType:
        return ir.LiteralStructType([llvm_type_of(t) for t in ty.payloads[idx]])

    def _emit_safepoint(self, ctx: "FunctionCtx") -> None:
        """If any preemption request is pending, call rw_safepoint(), which
        yields when the request is for this worker (spec 23). The fast path
        is one relaxed atomic load and a branch."""
        b = ctx.builder
        if self._freestanding:
            if b.block is ctx.function.entry_basic_block:
                # Keep the entry block for the locals, as the check would.
                start = ctx.function.append_basic_block("start")
                b.branch(start)
                b.position_at_end(start)
            return
        pending = b.load_atomic(self._rw_preempt_flag, "monotonic", 4)
        slow = ctx.function.append_basic_block("preempt")
        cont = ctx.function.append_basic_block("preempt.cont")
        b.cbranch(b.icmp_unsigned("!=", pending, ir.Constant(I32, 0)), slow, cont)
        b.position_at_end(slow)
        b.call(self._rw_safepoint, [])
        b.branch(cont)
        b.position_at_end(cont)

    def _sizeof(self, ty: ir.Type, b: ir.IRBuilder) -> ir.Value:
        """sizeof(ty) as an i64, via the GEP-on-null idiom."""
        return b.ptrtoint(b.gep(ir.Constant(ty.as_pointer(), None), [ir.Constant(I32, 1)]), I64)

    # ---------- lists and strings: literals, indexing, slicing (spec 29) ----------

    _SLICE_NONE = ir.Constant(I64, -(2 ** 63))

    def _list_push_value(self, ctx: "FunctionCtx", lst: ir.Value, list_ty: T.ListType,
                         elem: ir.Value) -> ir.Value:
        """Return lst with elem appended (copy-on-push)."""
        b = ctx.builder
        in_slot = ctx.alloca(RW_LIST_INT_TY)
        b.store(lst, in_slot)
        out_slot = ctx.alloca(RW_LIST_INT_TY)
        if list_ty is T.LIST_INT:
            b.call(self._rw_list_int_push, [out_slot, in_slot, elem])
        else:
            elem_llvm = llvm_type_of(list_ty.elem)
            elem_slot = ctx.alloca(elem_llvm)
            b.store(elem, elem_slot)
            b.call(self._rw_list_push,
                   [out_slot, in_slot, b.bitcast(elem_slot, I8P), self._sizeof(elem_llvm, b)])
        return b.load(out_slot)

    def _list_get(self, ctx: "FunctionCtx", list_slot: ir.Value, list_ty: T.ListType,
                  idx: ir.Value) -> ir.Value:
        """Bounds-checked element `idx` (already non-negative-normalised)."""
        b = ctx.builder
        if list_ty is T.LIST_INT:
            return b.call(self._rw_list_int_at, [list_slot, idx])
        elem_llvm = llvm_type_of(list_ty.elem)
        elem_slot = ctx.alloca(elem_llvm)
        b.call(self._rw_list_at,
               [b.bitcast(elem_slot, I8P), list_slot, idx, self._sizeof(elem_llvm, b)])
        return b.load(elem_slot)

    def _emit_list_lit(self, expr: A.ListLit, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        list_ty = self.sema.expr_types[id(expr)]
        assert isinstance(list_ty, T.ListType)
        slot = ctx.alloca(RW_LIST_INT_TY)
        b.call(self._rw_list_int_new if list_ty is T.LIST_INT else self._rw_list_new, [slot])
        lst: ir.Value = b.load(slot)
        for e in expr.elems:
            lst = self._list_push_value(ctx, lst, list_ty, self._emit_expr(e, ctx))
        return lst

    # ---------- Dict[K, V] (spec 31) ----------

    def _new_dict(self, b: ir.IRBuilder, dt: T.DictType) -> ir.Value:
        val_size = self._sizeof(llvm_type_of(dt.value), b)
        if dt.key is T.INT or dt.key is T.STRING:
            return b.call(self._rw_dict_new, [ir.Constant(I64, 0 if dt.key is T.INT else 1), val_size])
        hash_fn, eq_fn = self._dict_key_fns(dt.key)
        return b.call(self._rw_dict_new_keyed, [
            self._sizeof(llvm_type_of(dt.key), b), hash_fn.bitcast(I8P), eq_fn.bitcast(I8P), val_size])

    def _dict_key_fns(self, key: T.Type) -> Tuple[ir.Function, ir.Function]:
        """`i64 hash(key*)` and `i8 eq(key*, key*)` for the runtime (spec 90)."""
        fns = self._key_fns.get(key)
        if fns is None:
            ptr = llvm_type_of(key).as_pointer()
            hash_fn = ir.Function(self.mod, ir.FunctionType(I64, [I8P]), self.mod.get_unique_name("rw_key_hash"))
            b = ir.IRBuilder(hash_fn.append_basic_block("entry"))
            b.ret(self._emit_hash(b, key, b.load(b.bitcast(hash_fn.args[0], ptr)), ir.Constant(I64, 0)))
            eq_fn = ir.Function(self.mod, ir.FunctionType(I8, [I8P, I8P]), self.mod.get_unique_name("rw_key_eq"))
            b = ir.IRBuilder(eq_fn.append_basic_block("entry"))
            x, y = (b.load(b.bitcast(a, ptr)) for a in eq_fn.args)
            b.ret(b.zext(self._emit_eq(b, key, x, y, ir.Constant(I8P, None)), I8))
            hash_fn.linkage = eq_fn.linkage = "internal"
            fns = self._key_fns[key] = (hash_fn, eq_fn)
        return fns

    def _emit_hash(self, b: ir.IRBuilder, ty: T.Type, v: ir.Value, h: ir.Value) -> ir.Value:
        """The hash `h` extended with `v`. Equal values give equal hashes."""
        if ty is T.STRING:
            return b.call(self._rw_hash_str, [h, v])
        if isinstance(ty, T.TupleType):
            for i, t in enumerate(ty.elems):
                h = self._emit_hash(b, t, b.extract_value(v, i), h)
            return h
        if isinstance(ty, T.EnumType) and ty.has_data:
            fn = self._hash_fns.get(ty)
            if fn is None:
                # A function, since the enum may contain itself.
                fn = ir.Function(self.mod, ir.FunctionType(I64, [llvm_type_of(ty), I64]),
                                 self.mod.get_unique_name("rw_hash"))
                fn.linkage = "internal"
                self._hash_fns[ty] = fn
                self._emit_enum_hash_body(ty, fn)
            return b.call(fn, [v, h])
        if isinstance(v.type, ir.IntType) and v.type.width < 64:
            v = b.zext(v, I64)
        return b.call(self._rw_hash_int, [h, v])

    def _emit_enum_hash_body(self, ty: T.EnumType, fn: ir.Function) -> None:
        v, h = fn.args
        b = ir.IRBuilder(fn.append_basic_block("entry"))
        tag = b.extract_value(v, 0)
        h = b.call(self._rw_hash_int, [h, tag])
        plain = fn.append_basic_block("plain")
        ir.IRBuilder(plain).ret(h)
        sw = b.switch(tag, plain)
        for idx, payload in enumerate(ty.payloads):
            if payload:
                case = fn.append_basic_block("variant")
                sw.add_case(ir.Constant(I64, idx), case)
                b.position_at_end(case)
                out = h
                for t, x in self._variant_parts(b, ty, v, idx):
                    out = self._emit_hash(b, t, x, out)
                b.ret(out)

    def _spill(self, ctx: "FunctionCtx", value: ir.Value, ty: T.Type) -> ir.Value:
        """Store value in an entry-block slot and return it as an i8*."""
        slot = ctx.alloca(llvm_type_of(ty))
        ctx.builder.store(value, slot)
        return ctx.builder.bitcast(slot, I8P)

    def _chan_recv(self, ctx: "FunctionCtx", ch: ir.Value, ct: T.ChannelType) -> ir.Value:
        """Receive into an Option[T] value: tag = got a value (spec 44)."""
        b = ctx.builder
        val_llvm = llvm_type_of(ct.elem)
        slot = ctx.alloca(val_llvm)
        b.store(ir.Constant(val_llvm, None), slot)
        ok = b.call(self._rw_chan_recv, [ch, b.bitcast(slot, I8P)])
        opt = ir.Constant(llvm_type_of(T.option_of(ct.elem)), None)
        opt = b.insert_value(opt, b.zext(ok, I64), 0)
        return b.insert_value(opt, b.load(slot), 1)

    def _emit_chan_builtin(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        if call.callee == "chan_new":
            ct = self.sema.expr_types[id(call)]
            assert isinstance(ct, T.ChannelType)
            cap = self._emit_expr(call.args[0], ctx)
            return b.call(self._rw_chan_new, [cap, self._sizeof(llvm_type_of(ct.elem), b)])
        ch = self._emit_expr(call.args[0], ctx)
        ct = self.sema.expr_types[id(call.args[0])]
        assert isinstance(ct, T.ChannelType)
        if call.callee == "chan_send":
            v = self._spill(ctx, self._emit_expr(call.args[1], ctx), ct.elem)
            return b.call(self._rw_chan_send, [ch, v])
        if call.callee == "chan_recv":
            return self._chan_recv(ctx, ch, ct)
        return b.call(self._rw_chan_close, [ch])
    def _emit_future_control(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """cancel / cancelled / is_done / await_timeout (spec 82)."""
        b = ctx.builder
        if call.callee == "cancelled":
            return b.call(self._rw_cancelled, [])
        fut = self._emit_expr(call.args[0], ctx)
        if call.callee == "cancel":
            b.call(self._rw_cancel, [fut])
            return ir.Constant(I64, 0)
        if call.callee == "is_done":
            return b.call(self._rw_is_done, [fut])
        # await_timeout: Some(await f) if it finishes in time, else None.
        ms = self._emit_expr(call.args[1], ctx)
        opt_ty = self.sema.expr_types[id(call)]
        assert isinstance(opt_ty, T.OptionType)
        done = b.call(self._rw_wait_timeout, [fut, ms])
        done_bb = ctx.function.append_basic_block("await_timeout.done")
        end_bb = ctx.function.append_basic_block("await_timeout.end")
        start_bb = b.block
        b.cbranch(b.icmp_unsigned("!=", done, ir.Constant(I8, 0)), done_bb, end_bb)
        b.position_at_end(done_bb)
        some = ir.Constant(llvm_type_of(opt_ty), None)
        some = b.insert_value(some, ir.Constant(I64, 1), 0)
        some = b.insert_value(some, self._await_value(fut, opt_ty.inner, b), 1)
        done_end = b.block
        b.branch(end_bb)
        b.position_at_end(end_bb)
        phi = b.phi(llvm_type_of(opt_ty))
        phi.add_incoming(ir.Constant(llvm_type_of(opt_ty), None), start_bb)
        phi.add_incoming(some, done_end)
        return phi

    def _emit_overflow_arith(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """checked_* / saturating_* via LLVM's `*.with.overflow` (spec 83)."""
        b = ctx.builder
        ty = self.sema.expr_types[id(call.args[0])]
        assert isinstance(ty, T.IntType)
        lt = llvm_type_of(ty)
        l, r = (self._emit_expr(a, ctx) for a in call.args)
        kind, op = call.callee.split("_")
        res = {
            ("add", True): b.sadd_with_overflow, ("add", False): b.uadd_with_overflow,
            ("sub", True): b.ssub_with_overflow, ("sub", False): b.usub_with_overflow,
            ("mul", True): b.smul_with_overflow, ("mul", False): b.umul_with_overflow,
        }[(op, ty.signed)](l, r)
        value, overflow = b.extract_value(res, 0), b.extract_value(res, 1)
        if kind == "checked":
            opt_ty = llvm_type_of(self.sema.expr_types[id(call)])
            some = b.insert_value(ir.Constant(opt_ty, None), ir.Constant(I64, 1), 0)
            return b.select(overflow, ir.Constant(opt_ty, None), b.insert_value(some, value, 1))
        lo, hi = ir.Constant(lt, ty.min), ir.Constant(lt, ty.max)
        if not ty.signed:
            limit = lo if op == "sub" else hi
        else:
            # Which side it overflowed on: a + b and a - b leave the range on
            # the side b pushes to; a * b on the side of the product's sign.
            zero = ir.Constant(lt, 0)
            if op == "mul":
                below = b.icmp_signed("<", b.xor(l, r), zero)
            else:
                below = b.icmp_signed("<" if op == "add" else ">", r, zero)
            limit = b.select(below, lo, hi)
        return b.select(overflow, limit, value)

    def _emit_await_many(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """await_all: await each Future in order into a List[T].
        await_any: (index, value) of the first Future to finish (spec 45)."""
        b = ctx.builder
        lt = self.sema.expr_types[id(call.args[0])]
        assert isinstance(lt, T.ListType) and isinstance(lt.elem, T.FutureType)
        inner = lt.elem.inner
        slot = ctx.alloca(RW_LIST_INT_TY)
        b.store(self._emit_expr(call.args[0], ctx), slot)
        if call.callee == "await_any":
            idx = b.call(self._rw_await_any, [slot])
            value = self._await_value(self._list_get(ctx, slot, lt, idx), inner, b)
            tup = ir.Constant(llvm_type_of(T.TupleType([T.INT, inner])), None)
            return b.insert_value(b.insert_value(tup, idx, 0), value, 1)
        out_ty = T.list_of(inner)
        out = ctx.alloca(RW_LIST_INT_TY)
        b.call(self._rw_list_int_new if out_ty is T.LIST_INT else self._rw_list_new, [out])
        n = b.call(self._rw_list_int_len, [slot])
        idx_slot = ctx.alloca(I64)
        b.store(ir.Constant(I64, 0), idx_slot)
        cond_bb = ctx.function.append_basic_block("await_all.cond")
        body_bb = ctx.function.append_basic_block("await_all.body")
        end_bb = ctx.function.append_basic_block("await_all.end")
        b.branch(cond_bb)
        b.position_at_end(cond_bb)
        i = b.load(idx_slot)
        b.cbranch(b.icmp_signed("<", i, n), body_bb, end_bb)
        b.position_at_end(body_bb)
        value = self._await_value(self._list_get(ctx, slot, lt, i), inner, b)
        b.store(self._list_push_value(ctx, b.load(out), out_ty, value), out)
        b.store(b.add(i, ir.Constant(I64, 1)), idx_slot)
        b.branch(cond_bb)
        b.position_at_end(end_bb)
        return b.load(out)

    def _dict_keys_list(self, ctx: "FunctionCtx", d: ir.Value) -> ir.Value:
        out = ctx.alloca(RW_LIST_INT_TY)
        ctx.builder.call(self._rw_dict_keys, [out, d])
        return ctx.builder.load(out)

    def _emit_dict_builtin(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        if call.callee == "dict_new":
            dt = self.sema.expr_types[id(call)]
            assert isinstance(dt, T.DictType)
            return self._new_dict(b, dt)
        d = self._emit_expr(call.args[0], ctx)
        dt = self.sema.expr_types[id(call.args[0])]
        assert isinstance(dt, T.DictType)
        if call.callee in ("dict_keys", "dict_values"):
            out = ctx.alloca(RW_LIST_INT_TY)
            fn = self._rw_dict_keys if call.callee == "dict_keys" else self._rw_dict_values
            b.call(fn, [out, d])
            return b.load(out)
        key = self._spill(ctx, self._emit_expr(call.args[1], ctx), dt.key)
        if call.callee == "dict_has":
            return b.call(self._rw_dict_has, [d, key])
        if call.callee == "dict_remove":
            return b.call(self._rw_dict_remove, [d, key])
        # dict_get -> Option[V]: tag = found, value = the copied value (or 0).
        val_llvm = llvm_type_of(dt.value)
        val_slot = ctx.alloca(val_llvm)
        b.store(ir.Constant(val_llvm, None), val_slot)
        found = b.call(self._rw_dict_get, [d, key, b.bitcast(val_slot, I8P)])
        opt = ir.Constant(llvm_type_of(T.option_of(dt.value)), None)
        opt = b.insert_value(opt, b.zext(found, I64), 0)
        return b.insert_value(opt, b.load(val_slot), 1)

    def _emit_index(self, expr: A.Index, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        obj = self._emit_expr(expr.obj, ctx)
        idx = self._emit_expr(expr.index, ctx)
        obj_ty = self.sema.expr_types[id(expr.obj)]
        if isinstance(obj_ty, T.DictType):
            val_slot = ctx.alloca(llvm_type_of(obj_ty.value))
            args = [obj, self._spill(ctx, idx, obj_ty.key), b.bitcast(val_slot, I8P)]
            if obj_ty.key is T.INT or obj_ty.key is T.STRING:
                b.call(self._rw_dict_at, args)
            else:
                # Only the compiler knows how to show this key (spec 90).
                found = b.call(self._rw_dict_get, args)
                with b.if_then(b.icmp_unsigned("==", found, ir.Constant(I8, 0)), likely=False):
                    b.call(self._rw_dict_missing, [self._emit_str(b, obj_ty.key, idx)])
            return b.load(val_slot)
        if obj_ty is T.STRING:
            return b.call(self._rw_str_index, [obj, idx])
        if obj_ty is T.BYTES:
            return b.call(self._rw_bytes_at, [obj, idx])
        assert isinstance(obj_ty, T.ListType)
        slot = ctx.alloca(RW_LIST_INT_TY)
        b.store(obj, slot)
        n = b.call(self._rw_list_int_len, [slot])
        neg = b.icmp_signed("<", idx, ir.Constant(I64, 0))
        idx = b.select(neg, b.add(idx, n), idx)  # xs[-1] is the last element
        return self._list_get(ctx, slot, obj_ty, idx)

    def _emit_slice(self, expr: A.Slice, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        obj = self._emit_expr(expr.obj, ctx)
        start = self._emit_expr(expr.start, ctx) if expr.start is not None else self._SLICE_NONE
        stop = self._emit_expr(expr.stop, ctx) if expr.stop is not None else self._SLICE_NONE
        obj_ty = self.sema.expr_types[id(expr.obj)]
        if obj_ty is T.STRING or obj_ty is T.BYTES:
            return b.call(self._rw_str_slice_py, [obj, start, stop])
        assert isinstance(obj_ty, T.ListType)
        in_slot = ctx.alloca(RW_LIST_INT_TY)
        b.store(obj, in_slot)
        out_slot = ctx.alloca(RW_LIST_INT_TY)
        size = self._sizeof(llvm_type_of(obj_ty.elem), b)
        b.call(self._rw_list_slice, [out_slot, in_slot, start, stop, size])
        return b.load(out_slot)

    def _emit_foreach(self, stmt: A.ForEach, ctx: "FunctionCtx") -> None:
        """for var in <list|string>: an index loop over a value evaluated
        once; `continue` goes to the increment."""
        b = ctx.builder
        it_ty = self.sema.expr_types.get(id(stmt.iterable))
        elem_ty = self.sema.foreach_types[id(stmt)]
        if isinstance(stmt.iterable, A.RangeExpr):
            self._emit_range_foreach(stmt, stmt.iterable, ctx)
            return
        it_val = self._emit_expr(stmt.iterable, ctx)
        if isinstance(it_ty, T.ChannelType):
            self._emit_chan_foreach(stmt, ctx, it_val, it_ty)
            return
        if isinstance(it_ty, T.ClassType):
            self._emit_next_foreach(stmt, ctx, it_val, it_ty)
            return
        if isinstance(it_ty, T.DictType):
            # Iterate over a snapshot of the keys (spec 31).
            it_val = self._dict_keys_list(ctx, it_val)
            it_ty = T.list_of(it_ty.key)
        it_slot = ctx.alloca(llvm_type_of(it_ty))
        b.store(it_val, it_slot)
        if it_ty is T.STRING or it_ty is T.BYTES:
            n = b.call(self._rw_str_len, [it_val])
        else:
            n = b.call(self._rw_list_int_len, [it_slot])
        idx_slot = ctx.alloca(I64)
        b.store(ir.Constant(I64, 0), idx_slot)

        cond_bb = ctx.function.append_basic_block("for.cond")
        body_bb = ctx.function.append_basic_block("for.body")
        update_bb = ctx.function.append_basic_block("for.update")
        end_bb = ctx.function.append_basic_block("for.end")
        b.branch(cond_bb)
        b.position_at_end(cond_bb)
        self._emit_safepoint(ctx)
        i = b.load(idx_slot)
        b.cbranch(b.icmp_signed("<", i, n), body_bb, end_bb)

        b.position_at_end(body_bb)
        if it_ty is T.STRING:
            elem = b.call(self._rw_str_index, [b.load(it_slot), i])
        elif it_ty is T.BYTES:
            elem = b.load(b.gep(b.extract_value(it_val, 1), [i]))
        else:
            assert isinstance(it_ty, T.ListType)
            elem = self._list_get(ctx, it_slot, it_ty, i)
        self._emit_foreach_body(stmt, elem, elem_ty, (update_bb, end_bb), ctx)
        if not b.block.is_terminated:
            b.branch(update_bb)

        b.position_at_end(update_bb)
        b.store(b.add(b.load(idx_slot), ir.Constant(I64, 1)), idx_slot)
        b.branch(cond_bb)
        b.position_at_end(end_bb)

    def _emit_foreach_body(self, stmt: A.ForEach, elem: ir.Value, elem_ty: T.Type,
                           targets: Tuple[ir.Block, ir.Block], ctx: "FunctionCtx") -> None:
        """Bind the loop variables to `elem`, or to its parts (spec 91), and
        emit the body. `targets` is where continue and break go."""
        b = ctx.builder
        if len(stmt.names) == 1:
            binds = [(stmt.names[0], elem_ty, elem)]
        else:
            assert isinstance(elem_ty, T.TupleType)
            binds = [(name, t, b.extract_value(elem, i))
                     for i, (name, t) in enumerate(zip(stmt.names, elem_ty.elems, strict=True)) if name != "_"]
        saved = [(name, ctx.locals.get(name)) for name, _, _ in binds]
        for name, t, v in binds:
            slot = ctx.alloca(llvm_type_of(t), name=name)
            b.store(v, slot)
            ctx.locals[name] = slot
            ctx.bound.append((name, t, slot))
        ctx.loop_stack.append(targets)
        self._emit_block(stmt.body, ctx)
        ctx.loop_stack.pop()
        for name, old in saved:
            if old is None:
                del ctx.locals[name]
            else:
                ctx.locals[name] = old

    def _emit_pairing(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """enumerate, zip and dict_items: a new list of tuples (spec 91)."""
        b = ctx.builder
        list_ty = self.sema.expr_types[id(call)]
        assert isinstance(list_ty, T.ListType) and isinstance(list_ty.elem, T.TupleType)
        sources = [(self.sema.expr_types[id(a)], self._emit_expr(a, ctx)) for a in call.args]
        if call.callee == "dict_items":
            dt, d = sources[0]
            assert isinstance(dt, T.DictType)
            sources = list(zip((T.list_of(dt.key), T.list_of(dt.value)), self._dict_items(b, d), strict=True))
        n = b.extract_value(sources[0][1], 0)   # both lists and strings start with the length
        for _, v in sources[1:]:
            m = b.extract_value(v, 0)
            n = b.select(b.icmp_signed("<", m, n), m, n)
        tuple_ll = llvm_type_of(list_ty.elem)
        raw = b.call(self._malloc, [b.mul(b.add(n, ir.Constant(I64, 1)), self._sizeof(tuple_ll, b))])
        data = b.bitcast(raw, tuple_ll.as_pointer())
        with self._count_loop(b, n) as i:
            parts = [i] if call.callee == "enumerate" else []
            for t, v in sources:
                parts.append(b.call(self._rw_str_index, [v, i]) if t is T.STRING
                             else b.load(b.gep(b.extract_value(v, 1), [i])) if t is T.BYTES
                             else b.load(self._elem_ptr(b, v, t.elem, i)))
            tup: ir.Value = ir.Constant(tuple_ll, ir.Undefined)
            for k, p in enumerate(parts):
                tup = b.insert_value(tup, p, k)
            b.store(tup, b.gep(data, [i]))
        out: ir.Value = ir.Constant(RW_LIST_INT_TY, ir.Undefined)
        for k, x in enumerate((n, n, b.bitcast(raw, I64.as_pointer()))):
            out = b.insert_value(out, x, k)
        return out

    def _emit_chan_foreach(self, stmt: A.ForEach, ctx: "FunctionCtx", ch: ir.Value,
                           ct: T.ChannelType) -> None:
        """for v in ch: receive until the channel is closed and drained."""
        b = ctx.builder
        val_llvm = llvm_type_of(ct.elem)
        var_slot = ctx.alloca(val_llvm)
        cond_bb = ctx.function.append_basic_block("chan.recv")
        body_bb = ctx.function.append_basic_block("chan.body")
        end_bb = ctx.function.append_basic_block("chan.end")
        b.branch(cond_bb)
        b.position_at_end(cond_bb)
        self._emit_safepoint(ctx)
        ok = b.call(self._rw_chan_recv, [ch, b.bitcast(var_slot, I8P)])
        b.cbranch(b.icmp_unsigned("!=", ok, ir.Constant(I8, 0)), body_bb, end_bb)
        b.position_at_end(body_bb)
        self._emit_foreach_body(stmt, b.load(var_slot), ct.elem, (cond_bb, end_bb), ctx)
        if not b.block.is_terminated:
            b.branch(cond_bb)
        b.position_at_end(end_bb)

    def _emit_range_foreach(self, stmt: A.ForEach, rng: A.RangeExpr, ctx: "FunctionCtx") -> None:
        """`for x in range(...)` in a comprehension (spec 102)."""
        b = ctx.builder
        start, stop, step = (self._emit_expr(e, ctx) for e in (rng.start, rng.stop, rng.step))
        slot = ctx.alloca(I64)
        b.store(start, slot)
        cond_bb, body_bb, update_bb, end_bb = (
            ctx.function.append_basic_block(f"range.{n}") for n in ("cond", "body", "update", "end"))
        b.branch(cond_bb)
        b.position_at_end(cond_bb)
        self._emit_safepoint(ctx)
        i = b.load(slot)
        zero = ir.Constant(I64, 0)
        up = b.and_(b.icmp_signed(">", step, zero), b.icmp_signed("<", i, stop))
        down = b.and_(b.icmp_signed("<", step, zero), b.icmp_signed(">", i, stop))
        b.cbranch(b.or_(up, down), body_bb, end_bb)
        b.position_at_end(body_bb)
        self._emit_foreach_body(stmt, i, T.INT, (update_bb, end_bb), ctx)
        if not b.block.is_terminated:
            b.branch(update_bb)
        b.position_at_end(update_bb)
        b.store(b.add(i, step), slot)
        b.branch(cond_bb)
        b.position_at_end(end_bb)

    def _emit_list_comp(self, expr: A.ListComp, ctx: "FunctionCtx") -> ir.Value:
        """The loop of a comprehension, appending to a list no one else sees."""
        out = ctx.alloca(RW_LIST_INT_TY)
        ctx.builder.store(ir.Constant(RW_LIST_INT_TY, None), out)
        ctx.comp_lists.append(out)
        self._emit_foreach(expr.loop, ctx)
        ctx.comp_lists.pop()
        return ctx.builder.load(out)

    def _emit_comp_append(self, stmt: A.CompAppend, ctx: "FunctionCtx") -> None:
        b = ctx.builder
        next_bb = None
        if stmt.cond is not None:
            keep_bb, next_bb = (ctx.function.append_basic_block(f"comp.{n}") for n in ("keep", "next"))
            b.cbranch(b.icmp_unsigned("!=", self._emit_expr(stmt.cond, ctx), ir.Constant(I8, 0)), keep_bb, next_bb)
            b.position_at_end(keep_bb)
        ty = self.sema.expr_types[id(stmt.elem)]
        out = ctx.comp_lists[-1]
        elem = self._spill(ctx, self._emit_expr(stmt.elem, ctx), ty)
        atomic = T.is_integer(ty) or ty is T.FLOAT or ty is T.BOOL
        b.call(self._rw_list_append, [out, elem, self._sizeof(llvm_type_of(ty), b), ir.Constant(I8, int(atomic))])
        if next_bb is not None:
            b.branch(next_bb)
            b.position_at_end(next_bb)

    def _emit_next_foreach(self, stmt: A.ForEach, ctx: "FunctionCtx", rec: ir.Value,
                           cls: T.ClassType) -> None:
        """for x in <record>: call its `next` until that gives None (spec 99)."""
        b = ctx.builder
        next_bb = ctx.function.append_basic_block("next.call")
        body_bb = ctx.function.append_basic_block("next.body")
        end_bb = ctx.function.append_basic_block("next.end")
        b.branch(next_bb)
        b.position_at_end(next_bb)
        self._emit_safepoint(ctx)
        opt = b.call(self.funcs[cls.methods["next"]], [rec])
        b.cbranch(b.icmp_signed("!=", b.extract_value(opt, 0), ir.Constant(I64, 0)), body_bb, end_bb)
        b.position_at_end(body_bb)
        self._emit_foreach_body(stmt, b.extract_value(opt, 1), self.sema.foreach_types[id(stmt)],
                                (next_bb, end_bb), ctx)
        if not b.block.is_terminated:
            b.branch(next_bb)
        b.position_at_end(end_bb)

    def _emit_generic_list_op(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """list_push / list_at for List[T] with T != int (spec 22)."""
        b = ctx.builder
        list_ty = self.sema.expr_types[id(call.args[0])]
        assert isinstance(list_ty, T.ListType)
        elem_llvm = llvm_type_of(list_ty.elem)
        in_slot = ctx.alloca(RW_LIST_INT_TY)
        b.store(self._emit_expr(call.args[0], ctx), in_slot)
        elem_slot = ctx.alloca(elem_llvm)
        size = self._sizeof(elem_llvm, b)
        if call.callee == "list_push":
            b.store(self._emit_expr(call.args[1], ctx), elem_slot)
            out_slot = ctx.alloca(RW_LIST_INT_TY)
            b.call(self._rw_list_push, [out_slot, in_slot, b.bitcast(elem_slot, I8P), size])
            return b.load(out_slot)
        idx = self._emit_expr(call.args[1], ctx)
        b.call(self._rw_list_at, [b.bitcast(elem_slot, I8P), in_slot, idx, size])
        return b.load(elem_slot)

    def _emit_expr(self, expr: A.Expr, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        cdef = self.sema.const_refs.get(id(expr))
        if cdef is not None:
            # A module constant: emit its value in place (spec 35).
            return self._emit_expr(cdef.value, ctx)
        variant = self.sema.variant_refs.get(id(expr))
        if variant is not None:
            args = expr.args if isinstance(expr, (A.Call, A.CallValue)) else []
            return self._emit_variant(*variant, [self._emit_expr(a, ctx) for a in args], b)
        ref = self.sema.func_refs.get(id(expr))
        if ref is not None:
            # A function used as a value (a Name or `mod.f`, spec 21): its
            # environment-taking thunk with no environment (spec 71).
            return self._fn_value_of(ref)
        method = self.sema.method_refs.get(id(expr))
        if method is not None:
            # `p.m` as a value (spec 98): a method takes the record as an i8*
            # first, just as closure code takes its environment, so the record
            # is the environment.
            assert isinstance(expr, A.FieldAccess)
            recv = self._emit_expr(expr.obj, ctx)
            code = ir.Constant.literal_struct([self.funcs[method].bitcast(I8P), ir.Constant(I8P, None)])
            return b.insert_value(code, recv, 1)
        if isinstance(expr, A.FieldAccess):
            obj_ty = self.sema.expr_types[id(expr.obj)]
            assert isinstance(obj_ty, T.ClassType)
            return b.load(self._field_ptr(self._emit_expr(expr.obj, ctx), obj_ty, expr.field, b))
        if isinstance(expr, A.ConstValue):
            const = self._const_values.get(id(expr))
            if const is None:
                const = self._const_values[id(expr)] = self._constant(expr.value, expr.type)
            return const
        if isinstance(expr, A.IntLit):
            ity = self.sema.expr_types[id(expr)]
            assert isinstance(ity, T.IntType)
            # Two's complement in the type's width: u64 values above 2**63 and
            # the 128 of `-128` (an i8) are stored as their signed equivalent.
            half = 1 << (ity.bits - 1)
            return ir.Constant(llvm_type_of(ity), (expr.value + half) % (2 * half) - half)
        if isinstance(expr, A.FloatLit):
            return ir.Constant(F64, expr.value)
        if isinstance(expr, A.BoolLit):
            return ir.Constant(I8, 1 if expr.value else 0)
        if isinstance(expr, A.BytesLit):
            return self._emit_string_literal(expr.value, ctx.builder)
        if isinstance(expr, A.StringLit):
            return self._emit_string_literal(expr.value, b)
        if isinstance(expr, A.TupleLit):
            agg = ir.Constant(llvm_type_of(self.sema.expr_types[id(expr)]), None)
            for i, e in enumerate(expr.elems):
                agg = b.insert_value(agg, self._emit_expr(e, ctx), i)
            return agg
        if isinstance(expr, A.Index) and id(expr) in self.sema.tuple_index:
            return b.extract_value(self._emit_expr(expr.obj, ctx), self.sema.tuple_index[id(expr)])
        if isinstance(expr, A.ListLit):
            return self._emit_list_lit(expr, ctx)
        if isinstance(expr, A.ListComp):
            return self._emit_list_comp(expr, ctx)
        if isinstance(expr, A.DictLit):
            # rw_dict_new, then one rw_dict_set per entry (spec 36).
            dt = self.sema.expr_types[id(expr)]
            assert isinstance(dt, T.DictType)
            d = self._new_dict(b, dt)
            for k, v in zip(expr.keys, expr.values):
                key = self._spill(ctx, self._emit_expr(k, ctx), dt.key)
                val = self._spill(ctx, self._emit_expr(v, ctx), dt.value)
                b.call(self._rw_dict_set, [d, key, val])
            return d
        if isinstance(expr, A.Index):
            return self._emit_index(expr, ctx)
        if isinstance(expr, A.Slice):
            return self._emit_slice(expr, ctx)
        if isinstance(expr, A.CallValue) and id(expr) in self.sema.method_calls:
            # `e.m(args)` -> Class.m(e, args) (spec 33).
            assert isinstance(expr.callee, A.FieldAccess)
            recv = self._emit_expr(expr.callee.obj, ctx)
            fn = self.funcs[self.sema.method_calls[id(expr)]]
            return b.call(fn, [recv] + [self._emit_expr(a, ctx) for a in expr.args])
        if isinstance(expr, A.CallValue) and id(expr) in self.sema.call_resolution:
            # `mod.Class.f(args)`, a static method (spec 98)
            fn = self.funcs[self.sema.call_resolution[id(expr)]]
            return b.call(fn, [self._emit_expr(a, ctx) for a in expr.args])
        if isinstance(expr, A.CallValue):
            callee, fty = self._called_fn_value(expr, ctx)
            return self._call_fn_value(callee, fty, [self._emit_expr(a, ctx) for a in expr.args], b)
        if isinstance(expr, A.Lambda):
            return self._make_closure(self.sema.closures[id(expr)], ctx)
        if isinstance(expr, A.Name):
            slot = ctx.locals[expr.name]
            return b.load(slot)
        if isinstance(expr, A.UnaryOp):
            v = self._emit_expr(expr.operand, ctx)
            ty = self.sema.expr_types[id(expr.operand)]
            if expr.op == "-":
                if T.is_integer(ty):
                    return b.neg(v)
                else:
                    return b.fneg(v)
            if expr.op == "not":
                # v is i8 with 0/1; flip lsb
                return b.xor(v, ir.Constant(I8, 1))
            if expr.op == "~":
                # v is an integer; bitwise complement
                return b.not_(v)
            raise RuntimeError(f"bad unary {expr.op}")
        if isinstance(expr, A.BinOp):
            return self._emit_binop(expr, ctx)
        if isinstance(expr, A.Call):
            return self._emit_call(expr, ctx)
        if isinstance(expr, A.SpawnExpr):
            return self._emit_spawn(expr, ctx)
        if isinstance(expr, A.AwaitExpr):
            return self._emit_await(expr, ctx)
        if isinstance(expr, A.TryExpr):
            return self._emit_try(expr, ctx)
        if isinstance(expr, (A.SomeExpr, A.NoneExpr, A.OkExpr, A.ErrExpr)):
            # Start from all-zero (tag 0) and insert the tag and the payload
            # (spec 30): Some/Ok have tag 1; Some/Ok store at 1, Err at 2.
            zero = ir.Constant(llvm_type_of(self.sema.expr_types[id(expr)]), None)
            if isinstance(expr, A.NoneExpr):
                return zero
            v = self._emit_expr(expr.arg, ctx)
            if isinstance(expr, A.ErrExpr):
                return ctx.builder.insert_value(zero, v, 2)
            tagged = ctx.builder.insert_value(zero, ir.Constant(I64, 1), 0)
            return ctx.builder.insert_value(tagged, v, 1)
        if isinstance(expr, A.IfExpr):
            return self._emit_if_expr(expr, ctx)
        if isinstance(expr, A.MatchExpr):
            ty = self.sema.expr_types[id(expr)]
            slot = None if ty is T.VOID else ctx.alloca(llvm_type_of(ty), name="match.value")
            ctx.value_slots.append(slot)
            self._emit_stmt(expr.match, ctx)
            ctx.value_slots.pop()
            return b.load(slot) if slot is not None else ir.Constant(I64, ir.Undefined)
        if isinstance(expr, A.FormatExpr):
            return self._emit_format(expr, ctx)
        raise RuntimeError(f"unsupported expr: {type(expr).__name__}")

    def _emit_try(self, expr: A.TryExpr, ctx: "FunctionCtx") -> ir.Value:
        """`x?` (spec 79): on tag 0 return `None` / `Err(e)` from the
        function, running the pending cleanups like `return`; otherwise the
        payload at index 1."""
        b = ctx.builder
        tgt_ty = self.sema.expr_types[id(expr.target)]
        v = self._emit_expr(expr.target, ctx)
        tag = b.extract_value(v, 0)
        fail_bb = ctx.function.append_basic_block("try.fail")
        ok_bb = ctx.function.append_basic_block("try.ok")
        b.cbranch(b.icmp_signed("!=", tag, ir.Constant(I64, 0)), ok_bb, fail_bb)
        b.position_at_end(fail_bb)
        out = ir.Constant(llvm_type_of(ctx.return_ty), None)
        if isinstance(tgt_ty, T.ResultType):
            out = b.insert_value(out, b.extract_value(v, 2), 2)
        self._emit_cleanups(ctx, 0)
        b.ret(out)
        b.position_at_end(ok_bb)
        return b.extract_value(v, 1)

    def _emit_panic(self, msg: ir.Value, call: A.Call, ctx: "FunctionCtx") -> None:
        b = ctx.builder
        where = self._emit_string_literal(self._where(call.line, ctx), b)
        b.call(self._rw_panic_at, [msg, where])

    def _emit_unwrap(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """unwrap, expect and unwrap_or (spec 96): the payload at index 1, or
        a panic or the default on tag 0."""
        b = ctx.builder
        ty = self.sema.expr_types[id(call.args[0])]
        v, *rest = [self._emit_expr(a, ctx) for a in call.args]
        has_value = b.icmp_signed("!=", b.extract_value(v, 0), ir.Constant(I64, 0))
        if call.callee == "unwrap_or":
            return b.select(has_value, b.extract_value(v, 1), rest[0])
        fail_bb = ctx.function.append_basic_block("unwrap.fail")
        ok_bb = ctx.function.append_basic_block("unwrap.ok")
        b.cbranch(has_value, ok_bb, fail_bb)
        b.position_at_end(fail_bb)
        is_result = isinstance(ty, T.ResultType)
        msg = rest[0] if rest else self._emit_string_literal(f"unwrap of {'Err' if is_result else 'None'}", b)
        if isinstance(ty, T.ResultType) and T.not_printable(ty.err) is None:
            for part in (self._emit_string_literal(": ", b), self._emit_str(b, ty.err, b.extract_value(v, 2))):
                msg = b.call(self._rw_str_concat, [msg, part])
        self._emit_panic(msg, call, ctx)
        b.unreachable()
        b.position_at_end(ok_bb)
        return b.extract_value(v, 1)

    def _emit_map_err(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """map_err(r, f) (spec 96)."""
        b = ctx.builder
        v, f = [self._emit_expr(a, ctx) for a in call.args]
        out_ty = llvm_type_of(self.sema.expr_types[id(call)])
        zero = ir.Constant(out_ty, None)
        ok = b.insert_value(b.insert_value(zero, ir.Constant(I64, 1), 0), b.extract_value(v, 1), 1)
        is_ok = b.icmp_signed("!=", b.extract_value(v, 0), ir.Constant(I64, 0))
        start = b.block
        err_bb = ctx.function.append_basic_block("map_err.err")
        end_bb = ctx.function.append_basic_block("map_err.end")
        b.cbranch(is_ok, end_bb, err_bb)
        b.position_at_end(err_bb)
        e = self._call_fn_value(f, self.sema.expr_types[id(call.args[1])], [b.extract_value(v, 2)], b)
        err = b.insert_value(zero, e, 2)
        b.branch(end_bb)
        b.position_at_end(end_bb)
        phi = b.phi(out_ty)
        phi.add_incoming(ok, start)
        phi.add_incoming(err, err_bb)
        return phi

    def _emit_if_expr(self, expr: A.IfExpr, ctx: "FunctionCtx") -> ir.Value:
        # `then if cond else els` lowered to cbranch + phi, mirroring the
        # short-circuit and/or emission. Both branches are sema-checked to
        # share one type, so the phi node uses that type.
        b = ctx.builder
        cond = self._emit_expr(expr.cond, ctx)
        cond_i1 = b.icmp_unsigned("!=", cond, ir.Constant(I8, 0))
        then_bb = ctx.function.append_basic_block("tern.then")
        else_bb = ctx.function.append_basic_block("tern.else")
        end_bb = ctx.function.append_basic_block("tern.end")
        b.cbranch(cond_i1, then_bb, else_bb)

        b.position_at_end(then_bb)
        then_val = self._emit_expr(expr.then, ctx)
        then_bb_end = b.block
        b.branch(end_bb)

        b.position_at_end(else_bb)
        else_val = self._emit_expr(expr.els, ctx)
        else_bb_end = b.block
        b.branch(end_bb)

        b.position_at_end(end_bb)
        result_ty = llvm_type_of(self.sema.expr_types[id(expr)])
        phi = b.phi(result_ty)
        phi.add_incoming(then_val, then_bb_end)
        phi.add_incoming(else_val, else_bb_end)
        return phi

    def _emit_binop(self, expr: A.BinOp, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        op = expr.op

        # Short-circuit logical ops
        if op == "and":
            lhs = self._emit_expr(expr.left, ctx)
            lhs_i1 = b.icmp_unsigned("!=", lhs, ir.Constant(I8, 0))
            rhs_bb = ctx.function.append_basic_block("and.rhs")
            end_bb = ctx.function.append_basic_block("and.end")
            cur_bb = b.block
            b.cbranch(lhs_i1, rhs_bb, end_bb)
            b.position_at_end(rhs_bb)
            rhs = self._emit_expr(expr.right, ctx)
            rhs_bb_end = b.block
            b.branch(end_bb)
            b.position_at_end(end_bb)
            phi = b.phi(I8)
            phi.add_incoming(ir.Constant(I8, 0), cur_bb)
            phi.add_incoming(rhs, rhs_bb_end)
            return phi
        if op == "or":
            lhs = self._emit_expr(expr.left, ctx)
            lhs_i1 = b.icmp_unsigned("!=", lhs, ir.Constant(I8, 0))
            rhs_bb = ctx.function.append_basic_block("or.rhs")
            end_bb = ctx.function.append_basic_block("or.end")
            cur_bb = b.block
            b.cbranch(lhs_i1, end_bb, rhs_bb)
            b.position_at_end(rhs_bb)
            rhs = self._emit_expr(expr.right, ctx)
            rhs_bb_end = b.block
            b.branch(end_bb)
            b.position_at_end(end_bb)
            phi = b.phi(I8)
            phi.add_incoming(ir.Constant(I8, 1), cur_bb)
            phi.add_incoming(rhs, rhs_bb_end)
            return phi

        l = self._emit_expr(expr.left, ctx)
        r = self._emit_expr(expr.right, ctx)
        lty = self.sema.expr_types[id(expr.left)]
        if op in ("in", "not in"):
            found = self._emit_in(ctx, lty, l, self.sema.expr_types[id(expr.right)], r)
            return b.zext(found if op == "in" else b.not_(found), I8)
        if op in ("==", "!=") and T.is_compound(lty):
            same = self._emit_eq(b, lty, l, r, ir.Constant(I8P, None))
            return b.zext(same if op == "==" else b.not_(same), I8)
        is_float = lty is T.FLOAT
        is_int = T.is_integer(lty) or isinstance(lty, T.EnumType)
        signed = isinstance(lty, T.IntType) and lty.signed
        is_str = lty is T.STRING
        is_strlike = lty is T.STRING or lty is T.BYTES

        if op in ("/", "%") and is_int and self.checked:
            return self._checked_int_div(op, l, r, lty, expr, ctx)
        if op in ("+", "-", "*", "/", "%"):
            if is_int:
                table = {
                    "+": b.add, "-": b.sub, "*": b.mul,
                    "/": b.sdiv if signed else b.udiv, "%": b.srem if signed else b.urem,
                }
                return table[op](l, r)
            if is_float:
                table = {
                    "+": b.fadd, "-": b.fsub, "*": b.fmul,
                    "/": b.fdiv, "%": b.frem,
                }
                return table[op](l, r)
            if is_strlike and op == "+":
                return b.call(self._rw_str_concat, [l, r])
            raise RuntimeError(f"arith op {op} on {lty}")

        if op in ("&", "|", "^", "<<", ">>"):
            if is_int:
                table = {
                    "&": b.and_, "|": b.or_, "^": b.xor,
                    "<<": b.shl, ">>": b.ashr if signed else b.lshr,
                }
                return table[op](l, r)
            raise RuntimeError(f"bitwise op {op} on {lty}")

        if op in ("<", "<=", ">", ">=", "==", "!="):
            if is_int:
                pred = {
                    "<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "!=": "!=",
                }[op]
                i1 = b.icmp_signed(pred, l, r) if signed else b.icmp_unsigned(pred, l, r)
            elif is_float:
                pred = {
                    "<": "<", "<=": "<=", ">": ">", ">=": ">=",
                    "==": "==", "!=": "!=",
                }[op]
                i1 = b.fcmp_ordered(pred, l, r)
            elif (lty is T.BOOL or isinstance(lty, T.PtrType)) and op in ("==", "!="):
                i1 = b.icmp_unsigned(op, l, r)
            elif is_str and op in ("<", "<=", ">", ">="):
                cmp = b.call(self._rw_str_cmp, [l, r])
                i1 = b.icmp_signed(op, cmp, ir.Constant(I64, 0))
            elif is_strlike and op in ("==", "!="):
                eq_i8 = b.call(self._rw_str_eq, [l, r])
                i1 = b.icmp_unsigned("!=", eq_i8, ir.Constant(I8, 0))
                if op == "!=":
                    i1 = b.xor(i1, ir.Constant(ir.IntType(1), 1))
            else:
                raise RuntimeError(f"cmp op {op} on {lty}")
            return b.zext(i1, I8)

        raise RuntimeError(f"unknown binop {op}")

    def _emit_in(self, ctx: "FunctionCtx", ty: T.Type, x: ir.Value, container_ty: T.Type,
                 container: ir.Value) -> ir.Value:
        """`x in container` as an i1 (spec 89)."""
        b = ctx.builder
        if container_ty is T.STRING:
            return b.icmp_signed(">=", b.call(self._rw_str_find, [container, x]), ir.Constant(I64, 0))
        if container_ty is T.BYTES:
            one = b.insert_value(ir.Constant(RW_STR_TY, [ir.Constant(I64, 1), ir.Constant(I8P, None)]),
                                 self._spill(ctx, x, ty), 1)
            return b.icmp_signed(">=", b.call(self._rw_str_find, [container, one]), ir.Constant(I64, 0))
        if isinstance(container_ty, T.DictType):
            has = b.call(self._rw_dict_has, [container, self._spill(ctx, x, ty)])
            return b.icmp_unsigned("!=", has, ir.Constant(I8, 0))
        found_bb, end_bb = b.append_basic_block("in.found"), b.append_basic_block("in.end")
        with self._count_loop(b, b.extract_value(container, 0)) as i:
            item = b.load(self._elem_ptr(b, container, ty, i))
            next_bb = b.append_basic_block("in.next")
            b.cbranch(self._emit_eq(b, ty, item, x, ir.Constant(I8P, None)), found_bb, next_bb)
            b.position_at_end(next_bb)
        absent_bb = b.block
        b.branch(end_bb)
        b.position_at_end(found_bb)
        b.branch(end_bb)
        b.position_at_end(end_bb)
        phi = b.phi(ir.IntType(1))
        phi.add_incoming(ir.Constant(ir.IntType(1), 0), absent_bb)
        phi.add_incoming(ir.Constant(ir.IntType(1), 1), found_bb)
        return phi

    def _emit_conversion(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """int(x) / u8(x) / ... / float(x) / str(x) (spec 26, 73)."""
        b = ctx.builder
        v = self._emit_expr(call.args[0], ctx)
        at = self.sema.expr_types[id(call.args[0])]
        if call.callee in T.INT_TYPE_NAMES:
            dst = T.INT_TYPE_NAMES[call.callee]
            if at is T.FLOAT:
                return (b.fptosi if dst.signed else b.fptoui)(v, llvm_type_of(dst))
            if at is T.BOOL:
                return b.zext(v, llvm_type_of(dst)) if dst.bits > 8 else v
            assert isinstance(at, T.IntType)
            return self._int_cast(b, v, at, dst)
        if call.callee == "str":
            return self._emit_str(b, at, v)
        if call.callee == "float":
            if isinstance(at, T.IntType):
                return (b.sitofp if at.signed else b.uitofp)(v, F64)
            return v
        raise RuntimeError(f"unknown conversion {call.callee}")

    def _emit_format(self, expr: A.FormatExpr, ctx: "FunctionCtx") -> ir.Value:
        """`{x:spec}` (spec 92): the digits first, then sign and padding."""
        b = ctx.builder
        v = self._emit_expr(expr.value, ctx)
        t = self.sema.expr_types[id(expr.value)]
        spec = expr.spec
        base = {"x": 16, "X": -16, "o": 8, "b": 2}.get(spec.type)
        if base is not None:
            assert isinstance(t, T.IntType)
            text = b.call(self._rw_fmt_radix, [self._int_cast(b, v, t, T.INT if t.signed else T.U64),
                                               ir.Constant(I8, int(t.signed)), ir.Constant(I64, base)])
        elif spec.type in ("f", "e"):
            text = b.call(self._rw_fmt_float, [
                v, ir.Constant(I8, ord(spec.type)),
                ir.Constant(I64, 6 if spec.precision is None else spec.precision)])
        else:
            text = self._emit_str(b, t, v)
        align = spec.align or (">" if T.is_numeric(t) else "<")
        return b.call(self._rw_fmt_pad, [
            text, ir.Constant(I64, spec.width), ir.Constant(I8, ord(align)),
            self._emit_string_literal(spec.fill, b), ir.Constant(I8, int(spec.plus)), ir.Constant(I8, int(spec.zero))])

    def _emit_str(self, b: ir.IRBuilder, at: T.Type, v: ir.Value) -> ir.Value:
        """str(v) for any printable type."""
        if at is T.U64:
            return b.call(self._rw_str_from_u64, [v])
        if isinstance(at, T.IntType):
            return b.call(self._rw_str_from_int, [self._int_cast(b, v, at, T.INT)])
        if at is T.FLOAT:
            return b.call(self._rw_str_from_float, [v])
        if at is T.BOOL:
            is_true = b.icmp_unsigned("!=", v, ir.Constant(I8, 0))
            return b.select(is_true, self._emit_string_literal("true", b),
                            self._emit_string_literal("false", b))
        if at is T.STRING:
            return v
        if at is T.BYTES:
            return b.call(self._rw_bytes_repr, [v])
        sb = b.call(self._rw_sb_new, [])
        self._emit_fmt(b, at, v, sb, ir.Constant(I8P, None))
        return b.call(self._rw_sb_str, [sb])

    # ---------- structural == and str() (spec 88) ----------
    #
    # Each compound type gets an internal function that compares two values,
    # and one that appends a value's text to a string builder. Records and dicts
    # can be changed after they are built, so one that can hold its own type may
    # be part of a cycle: its functions link the pairs they are visiting through
    # frames on the stack, {outer frame, a, b}, and stop at one that is already
    # being visited.

    def _emit_eq(self, b: ir.IRBuilder, ty: T.Type, l: ir.Value, r: ir.Value,
                 active: ir.Value) -> ir.Value:
        """`l == r` as an i1."""
        if ty is T.FLOAT:
            return b.fcmp_ordered("==", l, r)
        if ty is T.STRING or ty is T.BYTES:
            return b.icmp_unsigned("!=", b.call(self._rw_str_eq, [l, r]), ir.Constant(I8, 0))
        if not T.is_compound(ty) or (isinstance(ty, T.EnumType) and not ty.has_data):
            return b.icmp_unsigned("==", l, r)
        fn = self._eq_fns.get(ty)
        if fn is None:
            llty = llvm_type_of(ty)
            fn = ir.Function(self.mod, ir.FunctionType(ir.IntType(1), [llty, llty, I8P]),
                             self.mod.get_unique_name("rw_eq"))
            fn.linkage = "internal"
            self._eq_fns[ty] = fn
            self._emit_eq_body(ty, fn)
        return b.call(fn, [l, r, active])

    def _emit_fmt(self, b: ir.IRBuilder, ty: T.Type, v: ir.Value, sb: ir.Value,
                  active: ir.Value) -> None:
        """Append the text of `v`, as an element of a compound value."""
        if ty is T.STRING:
            b.call(self._rw_sb_add_quoted, [sb, v])
            return
        if not T.is_compound(ty):
            b.call(self._rw_sb_add, [sb, self._emit_str(b, ty, v)])
            return
        fn = self._fmt_fns.get(ty)
        if fn is None:
            fn = ir.Function(self.mod, ir.FunctionType(ir.VoidType(), [llvm_type_of(ty), I8P, I8P]),
                             self.mod.get_unique_name("rw_fmt"))
            fn.linkage = "internal"
            self._fmt_fns[ty] = fn
            self._emit_fmt_body(ty, fn)
        b.call(fn, [v, sb, active])

    def _visit(self, b: ir.IRBuilder, ty: T.Type, l: ir.Value, r: ir.Value, active: ir.Value,
               seen_bb: ir.Block) -> ir.Value:
        """Branch to `seen_bb` when the pair is already being visited; else
        return the list of active frames extended with it."""
        if not T.contains_itself(ty):
            return active
        frame = self._entry_alloca(b, ir.LiteralStructType([I8P, I8P, I8P]))
        seen = b.call(self._rw_visiting, [active, l, r])
        fresh_bb = b.append_basic_block("fresh")
        b.cbranch(b.icmp_unsigned("!=", seen, ir.Constant(I8, 0)), seen_bb, fresh_bb)
        b.position_at_end(fresh_bb)
        for i, x in enumerate((active, l, r)):
            b.store(x, b.gep(frame, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
        return b.bitcast(frame, I8P)

    @staticmethod
    def _entry_alloca(b: ir.IRBuilder, ty: ir.Type) -> ir.AllocaInstr:
        with b.goto_entry_block():
            return b.alloca(ty)

    @contextmanager
    def _count_loop(self, b: ir.IRBuilder, n: ir.Value) -> Iterator[ir.Value]:
        """Emit the body of `for i in range(n)`, given i."""
        pre = b.block
        cond, body, done = (b.append_basic_block(x) for x in ("each", "each.body", "each.end"))
        b.branch(cond)
        b.position_at_end(cond)
        i = b.phi(I64)
        i.add_incoming(ir.Constant(I64, 0), pre)
        b.cbranch(b.icmp_signed("<", i, n), body, done)
        b.position_at_end(body)
        yield i
        i.add_incoming(b.add(i, ir.Constant(I64, 1)), b.block)
        b.branch(cond)
        b.position_at_end(done)

    @staticmethod
    def _elem_ptr(b: ir.IRBuilder, lst: ir.Value, elem: T.Type, i: ir.Value) -> ir.Value:
        """Pointer to element `i` of a list value, without a bounds check."""
        return b.gep(b.bitcast(b.extract_value(lst, 2), llvm_type_of(elem).as_pointer()), [i])

    def _dict_items(self, b: ir.IRBuilder, d: ir.Value) -> Tuple[ir.Value, ir.Value]:
        """The keys and the values of a dict, as two list values."""
        out = []
        for fn in (self._rw_dict_keys, self._rw_dict_values):
            slot = self._entry_alloca(b, RW_LIST_INT_TY)
            b.call(fn, [slot, d])
            out.append(b.load(slot))
        return out[0], out[1]

    def _variant_parts(self, b: ir.IRBuilder, ty: T.Type, v: ir.Value,
                       idx: int) -> List[Tuple[T.Type, ir.Value]]:
        """The values that variant `idx` of an Option, Result or enum holds.
        May only be emitted where the tag is known to be `idx`."""
        if isinstance(ty, T.OptionType):
            return [(ty.inner, b.extract_value(v, 1))] if idx == 1 else []
        if isinstance(ty, T.ResultType):
            return [(ty.ok, b.extract_value(v, 1)) if idx == 1 else (ty.err, b.extract_value(v, 2))]
        assert isinstance(ty, T.EnumType)
        if not ty.payloads[idx]:
            return []
        box = b.bitcast(b.extract_value(v, 1), self._payload_type(ty, idx).as_pointer())
        return [(t, b.load(b.gep(box, [ir.Constant(I32, 0), ir.Constant(I32, i)])))
                for i, t in enumerate(ty.payloads[idx])]

    def _fields(self, b: ir.IRBuilder, ty: T.ClassType, v: ir.Value) -> List[Tuple[str, T.Type, ir.Value]]:
        return [(name, t, b.load(self._field_ptr(v, ty, name, b))) for name, t in ty.fields]

    def _emit_eq_body(self, ty: T.Type, fn: ir.Function) -> None:
        l, r, active = fn.args
        b = ir.IRBuilder(fn.append_basic_block("entry"))
        differ, same = fn.append_basic_block("differ"), fn.append_basic_block("same")
        for bb, result in ((differ, 0), (same, 1)):
            ir.IRBuilder(bb).ret(ir.Constant(ir.IntType(1), result))

        def require(cond: ir.Value) -> None:
            ok = fn.append_basic_block("ok")
            b.cbranch(cond, ok, differ)
            b.position_at_end(ok)

        if isinstance(ty, T.ListType):
            n = b.extract_value(l, 0)
            require(b.icmp_signed("==", n, b.extract_value(r, 0)))
            with self._count_loop(b, n) as i:
                x, y = (b.load(self._elem_ptr(b, v, ty.elem, i)) for v in (l, r))
                require(self._emit_eq(b, ty.elem, x, y, active))
        elif isinstance(ty, T.DictType):
            other = self._entry_alloca(b, llvm_type_of(ty.value))
            require(b.icmp_signed("==", b.call(self._rw_dict_len, [l]), b.call(self._rw_dict_len, [r])))
            active = self._visit(b, ty, l, r, active, same)
            keys, values = self._dict_items(b, l)
            with self._count_loop(b, b.extract_value(keys, 0)) as i:
                key = b.bitcast(self._elem_ptr(b, keys, ty.key, i), I8P)
                found = b.call(self._rw_dict_get, [r, key, b.bitcast(other, I8P)])
                require(b.icmp_unsigned("!=", found, ir.Constant(I8, 0)))
                value = b.load(self._elem_ptr(b, values, ty.value, i))
                require(self._emit_eq(b, ty.value, value, b.load(other), active))
        elif isinstance(ty, T.TupleType):
            for i, t in enumerate(ty.elems):
                require(self._emit_eq(b, t, b.extract_value(l, i), b.extract_value(r, i), active))
        elif isinstance(ty, T.ClassType):
            active = self._visit(b, ty, l, r, active, same)
            for (_, t, x), (_, _, y) in zip(self._fields(b, ty, l), self._fields(b, ty, r), strict=True):
                require(self._emit_eq(b, t, x, y, active))
        else:
            tag = b.extract_value(l, 0)
            require(b.icmp_unsigned("==", tag, b.extract_value(r, 0)))
            sw = b.switch(tag, same)
            for idx in range(len(ty.variants) if isinstance(ty, T.EnumType) else 2):
                case = fn.append_basic_block("variant")
                sw.add_case(ir.Constant(I64, idx), case)
                b.position_at_end(case)
                for (t, x), (_, y) in zip(self._variant_parts(b, ty, l, idx),
                                          self._variant_parts(b, ty, r, idx), strict=True):
                    require(self._emit_eq(b, t, x, y, active))
                b.branch(same)
            return
        b.branch(same)

    def _emit_fmt_body(self, ty: T.Type, fn: ir.Function) -> None:
        v, sb, active = fn.args
        b = ir.IRBuilder(fn.append_basic_block("entry"))

        def add(text: str) -> None:
            b.call(self._rw_sb_add, [sb, self._emit_string_literal(text, b)])

        def add_all(parts: List[Tuple[str, T.Type, ir.Value]]) -> None:
            for i, (label, t, x) in enumerate(parts):
                if i or label:
                    add((", " if i else "") + label)
                self._emit_fmt(b, t, x, sb, active)

        def separator(i: ir.Value) -> None:
            with b.if_then(b.icmp_signed(">", i, ir.Constant(I64, 0))):
                add(", ")

        opening, closing = {T.ListType: ("[", "]"), T.DictType: ("{", "}"),
                            T.TupleType: ("(", ")")}.get(type(ty), ("", ""))
        if isinstance(ty, T.ClassType):
            opening, closing = ty.short_name + "(", ")"
        if isinstance(ty, (T.DictType, T.ClassType)):
            seen_bb = fn.append_basic_block("seen")
            entry = b.block
            b.position_at_end(seen_bb)
            add(opening + "..." + closing)
            b.ret_void()
            b.position_at_end(entry)
            active = self._visit(b, ty, v, v, active, seen_bb)
        if opening:
            add(opening)
        if isinstance(ty, T.ListType):
            with self._count_loop(b, b.extract_value(v, 0)) as i:
                separator(i)
                self._emit_fmt(b, ty.elem, b.load(self._elem_ptr(b, v, ty.elem, i)), sb, active)
        elif isinstance(ty, T.DictType):
            keys, values = self._dict_items(b, v)
            with self._count_loop(b, b.extract_value(keys, 0)) as i:
                separator(i)
                self._emit_fmt(b, ty.key, b.load(self._elem_ptr(b, keys, ty.key, i)), sb, active)
                add(": ")
                self._emit_fmt(b, ty.value, b.load(self._elem_ptr(b, values, ty.value, i)), sb, active)
        elif isinstance(ty, T.TupleType):
            add_all([("", t, b.extract_value(v, i)) for i, t in enumerate(ty.elems)])
        elif isinstance(ty, T.ClassType):
            add_all([(name + "=", t, x) for name, t, x in self._fields(b, ty, v)])
        else:
            if isinstance(ty, T.EnumType):
                names = [f"{ty.short_name}.{x}" for x in ty.variants]
            else:
                names = ["None", "Some"] if isinstance(ty, T.OptionType) else ["Err", "Ok"]
            has_data = not isinstance(ty, T.EnumType) or ty.has_data
            tag = b.extract_value(v, 0) if has_data else v
            end = fn.append_basic_block("end")
            sw = b.switch(tag, end)
            for idx, name in enumerate(names):
                case = fn.append_basic_block("variant")
                sw.add_case(ir.Constant(I64, idx), case)
                b.position_at_end(case)
                parts = self._variant_parts(b, ty, v, idx) if has_data else []
                add(name + ("(" if parts else ""))
                add_all([("", t, x) for t, x in parts])
                if parts:
                    add(")")
                b.branch(end)
            b.position_at_end(end)
        if closing:
            add(closing)
        b.ret_void()

    def _emit_ptr_builtin(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """C pointer helpers (spec 81)."""
        b = ctx.builder
        if call.callee == "ptr_null":
            return ir.Constant(I8P, None)
        args = [self._emit_expr(a, ctx) for a in call.args]
        if call.callee == "ptr_is_null":
            return b.zext(b.icmp_unsigned("==", args[0], ir.Constant(I8P, None)), I8)
        if call.callee == "bytes_ptr":
            return b.extract_value(args[0], 1)   # the data pointer of {len, ptr}
        fn = {"cstr": self._rw_cstr, "str_from_cstr": self._rw_str_from_cstr,
              "bytes_from_ptr": self._rw_bytes_from_ptr}[call.callee]
        return b.call(fn, args)

    def _emit_ptr_memory(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """Reading, writing, and making C pointers (spec 129)."""
        b = ctx.builder
        name = call.callee
        args = [self._emit_expr(a, ctx) for a in call.args]
        if name == "ptr_cast":
            return args[0]
        if name == "ptr_addr":
            return b.ptrtoint(args[0], I64)
        if name == "ptr_from_addr":
            return b.inttoptr(args[0], I8P)
        if name == "ptr_new":
            # From the allocator that is scanned: it may hold a pointer.
            cell = b.call(self._malloc, [ir.Constant(I64, 8)])
            b.store(args[0], b.bitcast(cell, args[0].type.as_pointer()))
            return cell
        ptr_type = self.sema.expr_types[id(call.args[0])]
        assert isinstance(ptr_type, T.PtrType)
        at = b.bitcast(args[0], llvm_type_of(ptr_type.elem).as_pointer())
        if name == "ptr_add":
            return b.bitcast(b.gep(at, [args[1]]), I8P)
        if name == "ptr_load":
            return b.load(at)
        if name == "ptr_store":
            return b.store(args[1], at)
        access = _VolatileLoad(b.block, at) if name == "ptr_load_volatile" else _VolatileStore(b.block, args[1], at)
        access.align = None   # that of the type
        b._insert(access)
        return access

    @staticmethod
    def _int_cast(b: ir.IRBuilder, v: ir.Value, src: T.IntType, dst: T.IntType) -> ir.Value:
        """Convert between integer types: truncate, or extend by the
        source's signedness (spec 80)."""
        if dst.bits == src.bits:
            return v
        if dst.bits < src.bits:
            return b.trunc(v, llvm_type_of(dst))
        return (b.sext if src.signed else b.zext)(v, llvm_type_of(dst))

    def _emit_call(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        if (
            call.module is None
            and (call.callee in ("float", "str") or call.callee in T.INT_TYPE_NAMES)
            and id(call) not in self.sema.call_resolution
            and id(call) not in self.sema.local_fn_calls
            and id(call) not in self.sema.constructor_calls
        ):
            return self._emit_conversion(call, ctx)
        method_key = self.sema.method_calls.get(id(call))
        if method_key is not None:
            # `x.m(args)` with x a local -> Class.m(x, args) (spec 33).
            assert call.module is not None
            recv = b.load(ctx.locals[call.module])
            return b.call(self.funcs[method_key],
                          [recv] + [self._emit_expr(a, ctx) for a in call.args])
        if id(call) in self.sema.local_fn_calls or id(call) in self.sema.field_fn_calls:
            callee, fty = self._called_fn_value(call, ctx)
            return self._call_fn_value(callee, fty, [self._emit_expr(a, ctx) for a in call.args], b)
        cls = self.sema.constructor_calls.get(id(call))
        if cls is not None:
            return self._emit_constructor(call, cls, ctx)
        # User-function calls (qualified or not) are recorded by sema in
        # call_resolution; builtins are not. This is the discriminator.
        key = self.sema.call_resolution.get(id(call))
        if key is not None:
            fn = self.funcs[key]
            args = [self._emit_expr(a, ctx) for a in call.args]
            return ctx.builder.call(fn, args)
        if call.callee == "print":
            arg_ast = call.args[0]
            v = self._emit_expr(arg_ast, ctx)
            aty = self.sema.expr_types[id(arg_ast)]
            if aty is T.U64:
                ctx.builder.call(self._rw_print_u64, [v])
            elif isinstance(aty, T.IntType):
                ctx.builder.call(self._rw_print_i64, [self._int_cast(b, v, aty, T.INT)])
            elif aty is T.FLOAT:
                ctx.builder.call(self._rw_print_f64, [v])
            elif aty is T.BOOL:
                ctx.builder.call(self._rw_print_bool, [v])
            elif aty is T.STRING:
                ctx.builder.call(self._rw_print_str, [v])
            else:
                b.call(self._rw_print_str, [self._emit_str(b, aty, v)])
            # `print` is void; produce a poison-ish placeholder is unsafe; print is only
            # used as a statement expression; return a zero i64 sentinel never used.
            return ir.Constant(I64, 0)
        if call.callee in ("unwrap", "expect", "unwrap_or"):
            return self._emit_unwrap(call, ctx)
        if call.callee == "map_err":
            return self._emit_map_err(call, ctx)
        if call.callee == "panic":
            msg = self._emit_expr(call.args[0], ctx)
            self._emit_panic(msg, call, ctx)
            return ir.Constant(I64, 0)
        if call.callee == "assert_eq":
            return self._emit_assert_eq(call, ctx)
        if call.callee in ("enumerate", "zip", "dict_items"):
            return self._emit_pairing(call, ctx)
        if call.callee == "len":
            arg_ast = call.args[0]
            v = self._emit_expr(arg_ast, ctx)
            aty = self.sema.expr_types[id(arg_ast)]
            if isinstance(aty, T.DictType):
                return ctx.builder.call(self._rw_dict_len, [v])
            if isinstance(aty, T.ChannelType):
                return ctx.builder.call(self._rw_chan_len, [v])
            if isinstance(aty, T.ListType):
                # rw_list_int_len takes a pointer to a stack copy; it only
                # reads `len`, so it serves every List[T].
                slot = ctx.alloca(RW_LIST_INT_TY)
                ctx.builder.store(v, slot)
                return ctx.builder.call(self._rw_list_int_len, [slot])
            return ctx.builder.call(self._rw_str_len, [v])
        if call.callee in ("ptr_null", "ptr_is_null", "cstr", "str_from_cstr", "bytes_ptr", "bytes_from_ptr"):
            return self._emit_ptr_builtin(call, ctx)
        if call.callee.startswith("ptr_"):
            return self._emit_ptr_memory(call, ctx)
        if call.callee in ("bytes_from_str", "str_from_bytes"):
            # Both are noops at the IR level: the value carries the
            # same {len, ptr} layout, only the sema type changes.
            return self._emit_expr(call.args[0], ctx)
        if call.callee in ("bytes_from_list", "list_from_bytes"):
            # Both are immutable, so they can share the bytes (spec 94). With
            # cap == len, a push copies them.
            v = self._emit_expr(call.args[0], ctx)
            n = b.extract_value(v, 0)
            if call.callee == "bytes_from_list":
                fields = [n, b.bitcast(b.extract_value(v, 2), I8P)]
            else:
                fields = [n, n, b.bitcast(b.extract_value(v, 1), I64.as_pointer())]
            out: ir.Value = ir.Constant(llvm_type_of(self.sema.expr_types[id(call)]), ir.Undefined)
            for i, x in enumerate(fields):
                out = b.insert_value(out, x, i)
            return out
        if call.callee in ("chan_new", "chan_send", "chan_recv", "chan_close"):
            return self._emit_chan_builtin(call, ctx)
        if call.callee in ("await_all", "await_any"):
            return self._emit_await_many(call, ctx)
        if call.callee in ("cancel", "cancelled", "is_done", "await_timeout"):
            return self._emit_future_control(call, ctx)
        if call.callee.startswith(("checked_", "saturating_")):
            return self._emit_overflow_arith(call, ctx)
        if call.callee in ("dict_new", "dict_get", "dict_has", "dict_remove", "dict_keys", "dict_values"):
            return self._emit_dict_builtin(call, ctx)
        if call.callee == "os_args":
            out = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_os_args, [out])
            return ctx.builder.load(out)
        if call.callee == "str_to_float":
            out = ctx.alloca(self._opt_float_ty)
            ctx.builder.call(self._rw_str_to_float, [out, self._emit_expr(call.args[0], ctx)])
            return ctx.builder.load(out)
        if call.callee == "os_getenv":
            out = ctx.alloca(self._opt_str_ty)
            ctx.builder.call(self._rw_os_getenv, [out, self._emit_expr(call.args[0], ctx)])
            return ctx.builder.load(out)
        if call.callee == "str_split":
            sv, sep = (self._emit_expr(a, ctx) for a in call.args)
            out_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_str_split, [out_slot, sv, sep])
            return ctx.builder.load(out_slot)
        if call.callee == "recv_from":
            fd, mx = (self._emit_expr(a, ctx) for a in call.args)
            out = ctx.alloca(self._datagram_ty)
            ctx.builder.call(self._rw_recv_from, [out, fd, mx])
            return ctx.builder.load(out)
        if call.callee == "fs_read_dir":
            out_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_fs_read_dir, [out_slot, self._emit_expr(call.args[0], ctx)])
            return ctx.builder.load(out_slot)
        if call.callee == "proc_start":
            in_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(self._emit_expr(call.args[0], ctx), in_slot)
            out_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_proc_start, [out_slot, in_slot])
            return ctx.builder.load(out_slot)
        if call.callee == "signal_wait":
            slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(self._emit_expr(call.args[0], ctx), slot)
            return ctx.builder.call(self._rw_signal_wait, [slot])
        if call.callee == "str_join":
            lv = self._emit_expr(call.args[0], ctx)
            sep = self._emit_expr(call.args[1], ctx)
            in_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(lv, in_slot)
            return ctx.builder.call(self._rw_str_join, [in_slot, sep])
        direct = {
            "str_find": self._rw_str_find,
            "str_slice": self._rw_str_slice,
            "str_starts_with": self._rw_str_starts_with,
            "str_from_int": self._rw_str_from_int,
            "str_strip": self._rw_str_strip,
            "str_lstrip": self._rw_str_lstrip,
            "str_rstrip": self._rw_str_rstrip,
            "str_rfind": self._rw_str_rfind,
            "str_lower": self._rw_str_lower,
            "str_upper": self._rw_str_upper,
            "str_replace": self._rw_str_replace,
            "str_contains": self._rw_str_contains,
            "str_ends_with": self._rw_str_ends_with,
            "sleep": self._rw_sleep_ms,
            "time_ms": self._rw_time_ms,
            "mono_ns": self._rw_mono_ns,
            "rand_int": self._rw_rand_int,
            "rand_float": self._rw_rand_float,
            "rand_seed": self._rw_rand_seed,
            "rand_bytes": self._rw_rand_bytes,
            "mutex_new": self._rw_mutex_new,
            "mutex_lock": self._rw_mutex_lock,
            "mutex_unlock": self._rw_mutex_unlock,
            "mutex_try_lock": self._rw_mutex_try_lock,
            "rwlock_new": self._rw_rwlock_new,
            "cond_new": self._rw_cond_new,
            "cond_wait": self._rw_cond_wait,
            **self._rw_lock_ops,
            "os_setenv": self._rw_os_setenv,
            "os_exit": self._rw_os_exit,
            "os_getcwd": self._rw_os_getcwd,
            "os_chdir": self._rw_os_chdir,
            "dial": self._rw_dial,
            "listen": self._rw_listen,
            "accept": self._rw_accept,
            "open": self._rw_open,
            "local_addr": self._rw_local_addr,
            "peer_addr": self._rw_peer_addr,
            "last_error": self._rw_last_error,
            "set_last_error": self._rw_set_last_error,
            "write_all": self._rw_write_all,
            "dial_timeout": self._rw_dial_timeout,
            "set_read_timeout": self._rw_set_read_timeout,
            "set_write_timeout": self._rw_set_write_timeout,
            "shutdown": self._rw_sock_shutdown,
            "set_nodelay": self._rw_set_nodelay,
            "set_keepalive": self._rw_set_keepalive,
            "set_backlog": self._rw_set_backlog,
            "byte_at": self._rw_byte_at,
            "chr": self._rw_chr,
            "str_from_byte": self._rw_str_from_byte,
            "fs_kind": self._rw_fs_kind,
            "fs_size": self._rw_fs_size,
            "fs_mtime_ms": self._rw_fs_mtime_ms,
            "fs_rename": self._rw_fs_rename,
            "fs_remove": self._rw_fs_remove,
            "fs_mkdir": self._rw_fs_mkdir,
            "proc_wait": self._rw_proc_wait,
            "gc_collect": self._rw_gc_collect,
            "send_to": self._rw_send_to,
            "gc_heap_size": self._rw_gc_heap_size,
            "proc_kill": self._rw_proc_kill,
            "error_name": self._rw_error_name,
            "error_message": self._rw_error_message,
        }
        if call.callee in direct:
            fn = direct[call.callee]
            args = [self._emit_expr(a, ctx) for a in call.args]
            return ctx.builder.call(fn, args)
        if call.callee == "str_to_int":
            sv = self._emit_expr(call.args[0], ctx)
            out_slot = ctx.alloca(RW_OPTION_INT_TY)
            ctx.builder.call(self._rw_str_to_int, [out_slot, sv])
            return ctx.builder.load(out_slot)
        if call.callee == "list_new" and self.sema.expr_types[id(call)] is not T.LIST_INT:
            slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_list_new, [slot])
            return ctx.builder.load(slot)
        if call.callee in ("list_push", "list_at") and self.sema.expr_types[id(call.args[0])] is not T.LIST_INT:
            return self._emit_generic_list_op(call, ctx)
        if call.callee == "list_new":
            # rw_list_int_new(rw_list_int *out) writes to a stack slot;
            # we then load the value back out as a SSA struct.
            slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_list_int_new, [slot])
            return ctx.builder.load(slot)
        if call.callee == "list_push":
            lv = self._emit_expr(call.args[0], ctx)
            vv = self._emit_expr(call.args[1], ctx)
            # Copy the input list onto the stack, call push with an
            # output slot, then load the new list back.
            in_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(lv, in_slot)
            out_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.call(self._rw_list_int_push, [out_slot, in_slot, vv])
            return ctx.builder.load(out_slot)
        if call.callee == "list_at":
            lv = self._emit_expr(call.args[0], ctx)
            iv = self._emit_expr(call.args[1], ctx)
            slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(lv, slot)
            return ctx.builder.call(self._rw_list_int_at, [slot, iv])
        if call.callee == "list_at_opt":
            lv = self._emit_expr(call.args[0], ctx)
            iv = self._emit_expr(call.args[1], ctx)
            in_slot = ctx.alloca(RW_LIST_INT_TY)
            ctx.builder.store(lv, in_slot)
            out_slot = ctx.alloca(RW_OPTION_INT_TY)
            ctx.builder.call(self._rw_list_int_at_opt, [out_slot, in_slot, iv])
            return ctx.builder.load(out_slot)
        if call.callee == "tcp_listen":
            v = self._emit_expr(call.args[0], ctx)
            return ctx.builder.call(self._rw_tcp_listen, [v])
        if call.callee == "tcp_accept":
            v = self._emit_expr(call.args[0], ctx)
            return ctx.builder.call(self._rw_tcp_accept, [v])
        if call.callee == "read":
            fd_v = self._emit_expr(call.args[0], ctx)
            mx_v = self._emit_expr(call.args[1], ctx)
            out_slot = ctx.alloca(RW_STR_TY)
            ctx.builder.call(self._rw_read, [out_slot, fd_v, mx_v])
            return ctx.builder.load(out_slot)
        if call.callee == "write":
            fd_v = self._emit_expr(call.args[0], ctx)
            b_v  = self._emit_expr(call.args[1], ctx)
            return ctx.builder.call(self._rw_write, [fd_v, b_v])
        if call.callee == "close":
            v = self._emit_expr(call.args[0], ctx)
            return ctx.builder.call(self._rw_close, [v])
        if call.callee == "file_open":
            path_v = self._emit_expr(call.args[0], ctx)
            mode_v = self._emit_expr(call.args[1], ctx)
            return ctx.builder.call(self._rw_file_open, [path_v, mode_v])
        # math intrinsics
        _math_unary = {
            "sqrt": "_llvm_sqrt", "floor": "_llvm_floor", "ceil": "_llvm_ceil",
            "exp": "_llvm_exp", "log": "_llvm_log", "sin": "_llvm_sin",
            "cos": "_llvm_cos", "fabs": "_llvm_fabs",
        }
        if call.callee in _math_unary:
            v = self._emit_expr(call.args[0], ctx)
            intr = getattr(self, _math_unary[call.callee])
            return ctx.builder.call(intr, [v])
        if call.callee == "pow":
            base_v = self._emit_expr(call.args[0], ctx)
            exp_v = self._emit_expr(call.args[1], ctx)
            return ctx.builder.call(self._llvm_pow, [base_v, exp_v])
        # Should be unreachable: sema records every user call in call_resolution
        # and rejects unknown names.
        raise RuntimeError(f"irgen: unresolved call to `{call.callee}`")

    # ---------- spawn / await ----------
    def _emit_spawn(self, expr: A.SpawnExpr, ctx: "FunctionCtx") -> ir.Value:
        """Pack the arguments into a heap block and start a fiber that runs a
        trampoline on it: rw_spawn_<slot>(trampoline, block)."""
        b = ctx.builder
        key, values, param_tys, ret_ty = self._spawn_target(expr.call, ctx)
        block_ty = ir.LiteralStructType([llvm_type_of(t) for t in param_tys])
        # The block may be empty; allocate at least one byte.
        size = self._sizeof(block_ty, b)
        zero = ir.Constant(I64, 0)
        raw = b.call(self._malloc, [b.select(b.icmp_unsigned(">", size, zero), size, ir.Constant(I64, 1))])
        block = b.bitcast(raw, block_ty.as_pointer())
        for i, v in enumerate(values):
            b.store(v, b.gep(block, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
        tramp = self._get_or_make_trampoline(key, block_ty, ret_ty)
        return b.call(self._decl_spawn(ret_ty), [tramp, raw])  # i8*

    def _spawn_target(
        self, call: Union[A.Call, A.CallValue], ctx: "FunctionCtx",
    ) -> Tuple[Union[FuncKey, T.FunctionType], List[ir.Value], List[T.Type], T.Type]:
        """Evaluate what `spawn call` needs in the spawning fiber (spec 86).
        Returns what to run (a function, or the type of a function value), the
        values of the argument block, their types, and the return type. A
        method's receiver, or the function value itself, comes first."""
        b = ctx.builder
        first: List[ir.Value] = []
        key = self.sema.method_calls.get(id(call))
        if key is not None:
            if isinstance(call, A.CallValue):
                assert isinstance(call.callee, A.FieldAccess)
                first = [self._emit_expr(call.callee.obj, ctx)]
            else:
                assert call.module is not None
                first = [b.load(ctx.locals[call.module])]
        else:
            key = self.sema.call_resolution.get(id(call))
        if key is not None:
            sig = self.sema.functions[key]
            values = first + [self._emit_expr(a, ctx) for a in call.args]
            return key, values, [t for _, t in sig.params], sig.return_type
        fv, fty = self._called_fn_value(call, ctx)
        assert isinstance(fty, T.FunctionType)
        values = [fv] + [self._emit_expr(a, ctx) for a in call.args]
        return fty, values, [fty, *fty.params], fty.ret

    def _emit_await(self, expr: A.AwaitExpr, ctx: "FunctionCtx") -> ir.Value:
        b = ctx.builder
        fut = self._emit_expr(expr.target, ctx)
        target_ty = self.sema.expr_types[id(expr.target)]
        assert isinstance(target_ty, T.FutureType)
        return self._await_value(fut, target_ty.inner, b)

    def _await_value(self, fut: ir.Value, ty: T.Type, b: ir.IRBuilder) -> ir.Value:
        """rw_await_<slot>(fut), narrowed back to a sized integer (spec 80) or
        loaded from its box (spec 86)."""
        v = b.call(self._decl_await(ty), [fut])
        if _spawn_boxed(ty):
            return b.load(b.bitcast(b.extract_value(v, 1), llvm_type_of(ty).as_pointer()))
        return self._int_cast(b, v, T.INT, ty) if isinstance(ty, T.IntType) else v

    def _get_or_make_trampoline(self, key: Union[FuncKey, T.FunctionType],
                                block_ty: ir.LiteralStructType, ret_ty: T.Type) -> ir.Function:
        """The function a fiber runs: load the argument block, free it, and
        call. One per function; function values share one per type (spec 86)."""
        cache_key = str(key) if isinstance(key, T.FunctionType) else key
        fn = self._trampolines.get(cache_key)
        if fn is not None:
            return fn
        if isinstance(key, T.FunctionType):
            name = "rw_trampoline_fnval"
        else:
            name = "rw_trampoline_" + self._symbol(key)[len("rw_user_"):]
        fty = ir.FunctionType(llvm_type_of(_spawn_slot(ret_ty)), [I8P])
        fn = ir.Function(self.mod, fty, self.mod.get_unique_name(name))
        self._trampolines[cache_key] = fn
        b = ir.IRBuilder(fn.append_basic_block("entry"))
        block = b.bitcast(fn.args[0], block_ty.as_pointer())
        args = [b.load(b.gep(block, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
                for i in range(len(block_ty.elements))]
        if isinstance(key, T.FunctionType):
            result = self._call_fn_value(args[0], key, args[1:], b)
        else:
            result = b.call(self.funcs[key], args)
        b.call(self._free, [fn.args[0]])
        if ret_ty is T.VOID:
            b.ret_void()
        elif isinstance(ret_ty, T.IntType):
            b.ret(self._int_cast(b, result, ret_ty, T.INT))   # widened for rw_spawn_i64
        elif _spawn_boxed(ret_ty):
            llty = llvm_type_of(ret_ty)
            box = b.call(self._malloc, [self._sizeof(llty, b)])
            b.store(result, b.bitcast(box, llty.as_pointer()))
            b.ret(b.insert_value(ir.Constant(RW_STR_TY, None), box, 1))
        else:
            b.ret(result)
        return fn

    # ---------- literals ----------
    def _panic_if(self, cond: ir.Value, message: str, ctx: "FunctionCtx") -> None:
        """Branch to a block that calls rw_panic(message) when cond holds."""
        b = ctx.builder
        fail = ctx.function.append_basic_block("check.fail")
        ok = ctx.function.append_basic_block("check.ok")
        b.cbranch(cond, fail, ok)
        b.position_at_end(fail)
        b.call(self._rw_panic, [self._emit_string_literal(message, b)])
        b.unreachable()
        b.position_at_end(ok)

    def _where(self, line: int, ctx: "FunctionCtx") -> str:
        """The place that a failed run-time check reports. A module of several
        files needs the file too (spec 117)."""
        path = self.program.paths.get(ctx.func_key[0] or self.program.root_name, "")
        file, at = self.program.locate(path, line)
        if self._cell is not None and ctx.func_key == (None, self._cell.name):
            return f"at line {at} of {file}"
        return f"in {ctx.func_key[1]} (line {at}" + (f" of {Path(file).name})" if file != path else ")")

    def _checked_int_div(self, op: str, l: ir.Value, r: ir.Value, ty: T.IntType, expr: A.BinOp,
                         ctx: "FunctionCtx") -> ir.Value:
        """Integer `/` and `%` without LLVM undefined behaviour (spec 42):
        dividing by zero panics, MIN / -1 panics for a signed type (the
        quotient does not fit), and MIN % -1 is 0."""
        b = ctx.builder
        lt = llvm_type_of(ty)
        where = self._where(expr.line, ctx)
        self._panic_if(b.icmp_signed("==", r, ir.Constant(lt, 0)),
                       f"division by zero {where}", ctx)
        if not ty.signed:
            return b.udiv(l, r) if op == "/" else b.urem(l, r)
        minus_one = b.icmp_signed("==", r, ir.Constant(lt, -1))
        if op == "/":
            overflow = b.and_(b.icmp_signed("==", l, ir.Constant(lt, ty.min)), minus_one)
            self._panic_if(overflow, f"integer overflow in division {where}", ctx)
            return b.sdiv(l, r)
        # x % -1 == 0 for every x; avoid srem's MIN % -1 trap.
        safe_r = b.select(minus_one, ir.Constant(lt, 1), r)
        return b.select(minus_one, ir.Constant(lt, 0), b.srem(l, safe_r))

    def _emit_assert_eq(self, call: A.Call, ctx: "FunctionCtx") -> ir.Value:
        """assert_eq(a, b) (spec 68): on inequality, print both values (a
        line diff for strings) with the location and exit(1)."""
        b = ctx.builder
        ty = self.sema.expr_types[id(call.args[0])]
        l = self._emit_expr(call.args[0], ctx)
        r = self._emit_expr(call.args[1], ctx)
        compound = T.is_compound(ty)
        if compound:
            eq = self._emit_eq(b, ty, l, r, ir.Constant(I8P, None))
            fail_fn = self._rw_assert_eq_fail_repr
        elif ty is T.FLOAT:
            eq = b.fcmp_ordered("==", l, r)
            fail_fn = self._rw_assert_eq_fail_f64
        elif ty is T.BYTES:
            compound = True
            eq = self._emit_eq(b, ty, l, r, ir.Constant(I8P, None))
            fail_fn = self._rw_assert_eq_fail_repr
        elif ty is T.STRING:
            eq = b.icmp_unsigned("!=", b.call(self._rw_str_eq, [l, r]), ir.Constant(I8, 0))
            fail_fn = self._rw_assert_eq_fail_str
        elif ty is T.BOOL:
            eq = b.icmp_unsigned("==", l, r)
            fail_fn = self._rw_assert_eq_fail_bool
        elif ty is T.U64:
            eq = b.icmp_signed("==", l, r)
            fail_fn = self._rw_assert_eq_fail_u64
        else:
            eq = b.icmp_signed("==", l, r)
            fail_fn = self._rw_assert_eq_fail_i64
            if isinstance(ty, T.IntType):
                l, r = self._int_cast(b, l, ty, T.INT), self._int_cast(b, r, ty, T.INT)
        fail = ctx.function.append_basic_block("assert_eq.fail")
        ok = ctx.function.append_basic_block("assert_eq.ok")
        b.cbranch(eq, ok, fail)
        b.position_at_end(fail)
        if compound:
            l, r = self._emit_str(b, ty, l), self._emit_str(b, ty, r)
        where = self._emit_string_literal(self._where(call.line, ctx), b)
        b.call(fail_fn, [l, r, where])
        b.unreachable()
        b.position_at_end(ok)
        return ir.Constant(I64, 0)

    # ---------- function values and closures (spec 71) ----------
    def _called_fn_value(self, call: Union[A.Call, A.CallValue],
                         ctx: "FunctionCtx") -> Tuple[ir.Value, T.Type]:
        """The function value a call goes through, and its type: a local
        (`f(x)`), a field of a local (`r.f(x)`), or any expression."""
        b = ctx.builder
        if isinstance(call, A.CallValue):
            return self._emit_expr(call.callee, ctx), self.sema.expr_types[id(call.callee)]
        if id(call) in self.sema.local_fn_calls:
            return b.load(ctx.locals[call.callee]), self.sema.local_fn_call_types[id(call)]
        cls = self.sema.field_fn_calls[id(call)]
        assert call.module is not None
        obj = b.load(ctx.locals[call.module])
        return (b.load(self._field_ptr(obj, cls, call.callee, b)),
                cls.fields[cls.field_index(call.callee)][1])

    def _call_fn_value(self, fv: ir.Value, fty: T.Type, args: list, b: ir.IRBuilder) -> ir.Value:
        assert isinstance(fty, T.FunctionType)
        code = b.bitcast(b.extract_value(fv, 0), closure_code_type(fty).as_pointer())
        return b.call(code, [b.extract_value(fv, 1)] + args)

    def _fn_value_of(self, key: FuncKey) -> ir.Value:
        """{thunk, null} for top-level function `key`: the thunk takes and
        ignores an environment, then calls the function."""
        thunk = self._thunks.get(key)
        if thunk is None:
            sig = self.sema.functions[key]
            fty = T.FunctionType([t for _, t in sig.params], sig.return_type)
            thunk = ir.Function(self.mod, closure_code_type(fty), "rw_fnval_" + self._symbol(key)[len("rw_user_"):])
            thunk.linkage = "internal"
            tb = ir.IRBuilder(thunk.append_basic_block("entry"))
            r = tb.call(self.funcs[key], list(thunk.args[1:]))
            if sig.return_type is T.VOID:
                tb.ret_void()
            else:
                tb.ret(r)
            self._thunks[key] = thunk
        return ir.Constant.literal_struct([thunk.bitcast(I8P), ir.Constant(I8P, None)])

    def _closure_fn(self, info) -> ir.Function:
        fn = self._closure_fns.get(info.key)
        if fn is None:
            mod, name = info.key
            sym = "rw_closure_" + (name if mod is None else f"{mod}.{name}")
            fn = ir.Function(self.mod, closure_code_type(info.type), sym)
            fn.linkage = "internal"
            self._closure_fns[info.key] = fn
            self._pending_closures.append(info)
        return fn

    def _env_type(self, info) -> ir.LiteralStructType:
        return ir.LiteralStructType([llvm_type_of(t) for _, t in info.captures])

    def _make_closure(self, info, ctx: "FunctionCtx") -> ir.Value:
        """Copy the captured values into a GC-heap environment and pair it
        with the closure's code."""
        b = ctx.builder
        fn = self._closure_fn(info)
        env: ir.Value = ir.Constant(I8P, None)
        if info.captures:
            env_ty = self._env_type(info)
            size = b.ptrtoint(b.gep(ir.Constant(env_ty.as_pointer(), None), [ir.Constant(I32, 1)]), I64)
            env = b.call(self._malloc, [size])
            typed = b.bitcast(env, env_ty.as_pointer())
            for i, (name, _) in enumerate(info.captures):
                field = b.gep(typed, [ir.Constant(I32, 0), ir.Constant(I32, i)])
                b.store(b.load(ctx.locals[name]), field)
        fv = ir.Constant(FN_VALUE_TY, ir.Undefined)
        fv = b.insert_value(fv, b.bitcast(fn, I8P), 0)
        return b.insert_value(fv, env, 1)

    def _emit_closure(self, info) -> None:
        fn = self._closure_fns[info.key]
        sig = self.sema.functions[info.key]
        b = ir.IRBuilder(fn.append_basic_block("entry"))
        locals_: Dict[str, ir.AllocaInstr] = {}
        env = fn.args[0]
        if info.captures:
            typed = b.bitcast(env, self._env_type(info).as_pointer())
            for i, (name, ty) in enumerate(info.captures):
                slot = b.alloca(llvm_type_of(ty), name=name)
                b.store(b.load(b.gep(typed, [ir.Constant(I32, 0), ir.Constant(I32, i)])), slot)
                locals_[name] = slot
        if info.self_name is not None:
            slot = b.alloca(FN_VALUE_TY, name=info.self_name)
            selfv = b.insert_value(ir.Constant(FN_VALUE_TY, ir.Undefined), b.bitcast(fn, I8P), 0)
            b.store(b.insert_value(selfv, env, 1), slot)
            locals_[info.self_name] = slot
        for (pname, pty), arg in zip(sig.params, fn.args[1:]):
            slot = b.alloca(llvm_type_of(pty), name=pname)
            b.store(arg, slot)
            locals_[pname] = slot
        ctx = FunctionCtx(builder=b, function=fn, locals=locals_,
                          return_ty=sig.return_type, gen=self, func_key=info.key)
        if self._debug is not None:
            self._debug.enter_function(ctx, info.func)
            self_type = [(info.self_name, info.type)] if info.self_name is not None else []
            for name, ty in [*info.captures, *self_type]:
                self._debug.declare(ctx, name, ty, locals_[name])
            for i, (pname, pty) in enumerate(sig.params, 2):   # after the environment
                self._debug.declare(ctx, pname, pty, locals_[pname], i)
        self._emit_safepoint(ctx)
        self._emit_block(info.func.body, ctx)
        if not ctx.builder.block.is_terminated:
            self._emit_cleanups(ctx, 0)
            if sig.return_type is T.VOID:
                ctx.builder.ret_void()
            else:
                ctx.builder.unreachable()

    def _static(self, value: ir.Constant) -> ir.Constant:
        """An i8* to `value`, stored in the program's read-only data."""
        g = ir.GlobalVariable(self.mod, value.type, name=f".const.{self._string_const_counter}")
        self._string_const_counter += 1
        g.global_constant = True
        g.linkage = "private"
        g.initializer = value
        return g.bitcast(I8P)

    def _constant(self, v: Any, ty: T.Type) -> ir.Constant:
        """The LLVM constant for a value computed by consteval (spec 97).
        Contents of lists, strings, and enum payloads are static data, so using
        a constant allocates nothing."""
        llty = llvm_type_of(ty)

        def struct(*parts: ir.Constant) -> ir.Constant:
            return ir.Constant(llty, list(parts))

        def tag(n: int) -> ir.Constant:
            return ir.Constant(I64, n)

        if ty is T.STRING or ty is T.BYTES:
            data = v.encode("utf-8") if isinstance(v, str) else v
            return struct(tag(len(data)), self._static(ir.Constant(ir.ArrayType(I8, len(data)), bytearray(data))))
        if isinstance(ty, T.ListType):
            elem = llvm_type_of(ty.elem)
            items = ir.Constant(ir.ArrayType(elem, len(v)), [self._constant(x, ty.elem) for x in v])
            # The capacity equals the length, so a push copies the elements.
            return struct(tag(len(v)), tag(len(v)), self._static(items).bitcast(I64.as_pointer()))
        if isinstance(ty, T.TupleType):
            return struct(*(self._constant(x, t) for x, t in zip(v, ty.elems, strict=True)))
        if isinstance(ty, T.OptionType):
            return struct(tag(1), self._constant(v[0], ty.inner)) if v else ir.Constant(llty, None)
        if isinstance(ty, T.ResultType):
            ok, x = v
            none_ok, none_err = (ir.Constant(llvm_type_of(t), None) for t in (ty.ok, ty.err))
            return struct(tag(1), self._constant(x, ty.ok), none_err) if ok else struct(
                tag(0), none_ok, self._constant(x, ty.err))
        if isinstance(ty, T.EnumType) and ty.has_data:
            idx, values = v
            if not values:
                return struct(tag(idx), ir.Constant(I8P, None))
            box = [self._constant(x, t) for x, t in zip(values, ty.payloads[idx], strict=True)]
            return struct(tag(idx), self._static(ir.Constant(self._payload_type(ty, idx), box)))
        return ir.Constant(llty, int(v) if ty is T.BOOL else v)

    def _emit_string_literal(self, s: Union[str, bytes], b: ir.IRBuilder) -> ir.Value:
        data = s.encode("utf-8") if isinstance(s, str) else s
        arr_ty = ir.ArrayType(I8, len(data))
        name = f".str.{self._string_const_counter}"
        self._string_const_counter += 1
        g = ir.GlobalVariable(self.mod, arr_ty, name=name)
        g.global_constant = True
        g.linkage = "private"
        g.initializer = ir.Constant(arr_ty, bytearray(data))
        # Bitcast to i8* and construct {i64, i8*}
        ptr = b.bitcast(g, I8P)
        # Build constant {len, ptr} as a struct value.
        agg = ir.Constant(RW_STR_TY, [ir.Constant(I64, len(data)), ir.Constant(I8P, None)])
        # We can't put a non-constant pointer into a constant aggregate at module-level
        # use insertvalue at runtime.
        agg = b.insert_value(agg, ir.Constant(I64, len(data)), 0)
        agg = b.insert_value(agg, ptr, 1)
        return agg


class _Functions(Dict[FuncKey, ir.Function]):
    """The LLVM functions, each declared when it is first asked for."""

    def __init__(self, declare: Callable[[FuncKey], ir.Function]) -> None:
        super().__init__()
        self._declare = declare

    def __missing__(self, key: FuncKey) -> ir.Function:
        fn = self[key] = self._declare(key)
        return fn


class FunctionCtx:
    def __init__(
        self,
        builder: ir.IRBuilder,
        function: ir.Function,
        locals: Dict[str, ir.AllocaInstr],
        return_ty: T.Type,
        gen: "IRGen",
        func_key: FuncKey,
    ) -> None:
        self.builder = builder
        self.function = function
        self.locals = locals
        self.return_ty = return_ty
        self.gen = gen
        # (module, name) of the function being emitted. Used to key local_types.
        self.func_key = func_key
        # Stack of enclosing loops as (cond_bb, end_bb); continue -> cond_bb,
        # break -> end_bb. Pushed/popped around each While body emission.
        self.loop_stack: list = []
        # Where the arms of the enclosing match expressions put their value;
        # None if no arm has one (spec 110).
        self.value_slots: List[Optional[ir.Value]] = []
        # Pending cleanups (spec 47), innermost last: ("defer", stmt, depth)
        # or ("with", (value, type), depth), where depth is len(loop_stack)
        # when pushed. Emitted before return / break / continue leaves them.
        self.cleanups: list = []
        # The lists under construction by comprehensions (spec 102), innermost last.
        self.comp_lists: List[ir.AllocaInstr] = []
        # Debug information (spec 120): the scope of the current block, whether
        # the body of the function was entered, and the locals that the next
        # block starts with, such as those of a `case`: (name, type, slot).
        self.scope: Any = None
        self.in_body = False
        self.bound: List[Tuple[str, T.Type, ir.Value]] = []

    def alloca(self, ty: ir.Type, name: str = "") -> ir.AllocaInstr:
        """Allocate a stack slot at the start of the entry block. An alloca
        emitted where a local is declared would run on every loop iteration
        and grow the (64 KiB) fiber stack without bound."""
        entry = self.function.entry_basic_block
        ab = ir.IRBuilder(entry)
        ab.position_at_start(entry)
        return ab.alloca(ty, name=name)


def generate(program: LoadedProgram, sema: SemaResult, checked: bool = True, debug: Optional[str] = None,
             cell: Optional[Cell] = None, freestanding: bool = False, triple: Optional[str] = None) -> ir.Module:
    """`debug` adds debug information (spec 120): "plain" or "optimized", by
    what will be done with the module."""
    with deep_recursion(lambda: too_deep(program.paths.get(program.root_name, "<input>"))):
        return IRGen(program, sema, checked, debug, cell, freestanding=freestanding, triple=triple).generate()


def generate_module(program: LoadedProgram, sema: SemaResult, name: Optional[str], checked: bool = True,
                    debug: Optional[str] = None, triple: Optional[str] = None) -> ir.Module:
    """The module `name` alone (spec 126); None is the entry module."""
    path = program.paths[program.root_name if name is None else name]
    main_file = program.files.get(path, [path])[0]
    with deep_recursion(lambda: too_deep(path)):
        return IRGen(program, sema, checked, debug, main_file=main_file, triple=triple).generate_module(name)
