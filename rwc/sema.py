"""Semantic analysis: type checking + symbol resolution.

Produces a `SemaResult` containing:
- a function table (name -> signature)
- an `expr_types` map from AST expression nodes to concrete Types
- a `local_types` map from (function, var_name) to Type

Errors are collected and raised together in one CompileError (spec 84).
"""

from __future__ import annotations

import copy
import re
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple, Union, get_args

from . import assembly
from . import ast_nodes as A
from . import types as T
from .consteval import ConstError, evaluate
from .diagnostics import (
    MAX_ERRORS,
    CompileError,
    Diagnostic,
    Label,
    conversion_hint,
    deep_recursion,
    did_you_mean,
    too_deep,
)
from .loader import LoadedProgram, stdlib_dir


# A function is identified by (module, name). The entry (root) module uses
# module=None; imported modules use their import name. See spec 17.
FuncKey = Tuple[Optional[str], str]


# ---------- match exhaustiveness (spec 75) ----------
# A pattern is ("any",), ("lit", value), ("tuple", [patterns]), or
# ("ctor", case index, [patterns]) for a type `_cases` splits.
_Pat = tuple


def _cases(ty: T.Type) -> Optional[List[Tuple[object, str, List[T.Type]]]]:
    """The cases of a finite type, as (key, shown name, payload types), or
    None for a type whose values cannot be listed."""
    if ty is T.BOOL:
        return [(True, "true", []), (False, "false", [])]
    if isinstance(ty, T.EnumType):
        return [(i, f"{ty.template or ty}.{v}", ty.payloads[i]) for i, v in enumerate(ty.variants)]
    if isinstance(ty, T.OptionType):
        return [("Some", "Some", [ty.inner]), ("None", "None", [])]
    if isinstance(ty, T.ResultType):
        return [("Ok", "Ok", [ty.ok]), ("Err", "Err", [ty.err])]
    return None


def _show(ty: T.Type, value: object = None) -> str:
    if value is None:
        return "_"
    for key, shown, _ in _cases(ty) or []:
        if key == value:
            return shown
    return repr(value)


def _missing_case(rows: List[List[_Pat]], tys: List[T.Type]) -> Optional[List[str]]:
    """A value, one shown pattern per column of `tys`, that no row of the
    pattern matrix matches, or None when the rows cover every value.
    bool, enums, Option, Result, and tuples are split into their cases here;
    int and string have values no list of literals covers, so only `_` / a
    binding covers them."""
    if not tys:
        return None if rows else []
    ty, rest = tys[0], tys[1:]
    if isinstance(ty, T.TupleType):
        n = len(ty.elems)
        expanded = [
            (r[0][1] if r[0][0] == "tuple" else [("any",)] * n) + r[1:]
            for r in rows
        ]
        w = _missing_case(expanded, list(ty.elems) + rest)
        if w is None:
            return None
        return ["(" + ", ".join(w[:n]) + ")"] + w[n:]
    cases = _cases(ty)
    # A type with payloads may be recursive: split it only where a pattern
    # looks inside, so that this ends.
    if cases is not None and (all(not sub for _, _, sub in cases)
                              or any(r[0][0] != "any" for r in rows)):
        for key, shown, sub in cases:
            n = len(sub)
            spec: List[List[_Pat]] = []
            for r in rows:
                if r[0][0] == "any":
                    spec.append([("any",)] * n + r[1:])
                elif r[0][1] == key:
                    spec.append((r[0][2] if r[0][0] == "ctor" else []) + r[1:])
            w = _missing_case(spec, sub + rest)
            if w is not None:
                return [shown + ("(" + ", ".join(w[:n]) + ")" if n else "")] + w[n:]
        return None
    default = [r[1:] for r in rows if r[0][0] == "any"]
    w = _missing_case(default, rest)
    return None if w is None else [_show(ty)] + w


# A user-declared named type: a record (spec 20) or an enum (spec 77).
_UserType = Union[T.ClassType, T.EnumType]


@dataclass
class FuncSig:
    name: str
    params: List[Tuple[str, T.Type]]
    return_type: T.Type
    node: A.FuncDef
    module: Optional[str] = None
    never: bool = False  # declared `-> Never` (spec 95); return_type is void


@dataclass
class ClosureInfo:
    """A nested `def` or a `lambda` (spec 71), compiled as its own function
    `key` taking an environment of `captures` (copied by value when the
    closure is created) before its parameters."""
    key: FuncKey
    func: A.FuncDef
    captures: List[Tuple[str, T.Type]]
    self_name: Optional[str]
    type: T.FunctionType


@dataclass
class _Instance:
    """A generic function with types for its type parameters, whose body is
    still to be checked (spec 108)."""
    key: FuncKey
    types: Dict[str, T.Type]
    depth: int   # how many instances led to this one
    origin: str  # where it was first needed: `file:line`


@dataclass
class _Generic:
    """What a call with type parameters is checked against."""
    names: List[str]    # of the type parameters
    params: List[T.Type]
    ret: T.Type
    defaults: List[Optional[A.Expr]]


@dataclass
class _ClosureCtx:
    candidates: set
    used: set


@dataclass
class _MatchValue:
    """A match expression whose arms are being checked (spec 110)."""
    loops: int                      # how many loops were open around it
    type: Optional[T.Type] = None   # of the first arm that has a value


@dataclass
class _Frame:
    """A function or closure body being checked: the locals it declares
    (name, line, col) and the names read in it, for the unused-variable
    warning (spec 73)."""
    decls: List[Tuple[str, int, int]] = field(default_factory=list)
    used: set = field(default_factory=set)


@dataclass
class Cell:
    """What `rwc repl` runs next (spec 124): a function whose variables go on
    living. `enter` gives those of the earlier cells."""
    name: str
    enter: Callable[["Sema"], Dict[str, T.Type]]
    # Filled in by Sema: the variables at the start and at the end, and which
    # of the earlier ones were declared again.
    before: Dict[str, T.Type] = field(default_factory=dict)
    after: Dict[str, T.Type] = field(default_factory=dict)
    redeclared: set = field(default_factory=set)
    # Where to load and to store them: the number of a slot, by name.
    load: Dict[str, int] = field(default_factory=dict)
    store: Dict[str, int] = field(default_factory=dict)


@dataclass
class SemaResult:
    filename: str
    functions: Dict[FuncKey, FuncSig]
    # The instances of generic functions, which are in `functions` too (spec 108).
    instances: List[FuncKey] = field(default_factory=list)
    # Warnings (spec 73), in source order per function. Each has a `code`.
    warnings: List[Diagnostic] = field(default_factory=list)
    # id(expr_node) -> Type. We use object identity to avoid dataclass hash issues.
    expr_types: Dict[int, T.Type] = field(default_factory=dict)
    # (module, func_name, var_name) -> declared Type
    local_types: Dict[Tuple[Optional[str], str, str], T.Type] = field(default_factory=dict)
    # id(Call) -> resolved (module, name) of the target user function. irgen
    # uses this to pick the right LLVM symbol regardless of how the call was
    # written (qualified, unqualified, or — in later PRs — via from/as).
    call_resolution: Dict[int, FuncKey] = field(default_factory=dict)
    # id(Call) -> record type, for calls that construct a record (spec 20).
    constructor_calls: Dict[int, T.ClassType] = field(default_factory=dict)
    # Function values (spec 21). func_refs: id(Name/FieldAccess) -> the
    # referenced function. local_fn_calls: ids of `h(...)` calls through a
    # local. field_fn_calls: id(Call) -> record type, for `r.f(...)` where r
    # is a local record and f a function-valued field.
    func_refs: Dict[int, FuncKey] = field(default_factory=dict)
    local_fn_calls: set[int] = field(default_factory=set)
    field_fn_calls: Dict[int, T.ClassType] = field(default_factory=dict)
    # id(ForEach) -> type of its loop variable (spec 29). Kept per loop, not
    # per name, because sibling loops may reuse a name with another type.
    foreach_types: Dict[int, T.Type] = field(default_factory=dict)
    # id(VarDecl or declaring Assign) -> the declared type (spec 32). Kept
    # per statement because sibling blocks may declare one name with
    # different types.
    decl_types: Dict[int, T.Type] = field(default_factory=dict)
    # Method calls (spec 33): id(Call | CallValue) -> the method's function key.
    method_calls: Dict[int, FuncKey] = field(default_factory=dict)
    # Methods used as values (spec 98): id(FieldAccess) -> the method's key.
    method_refs: Dict[int, FuncKey] = field(default_factory=dict)
    # id(With) -> the resource type (spec 47).
    with_types: Dict[int, T.Type] = field(default_factory=dict)
    # id(Name | FieldAccess) -> the constant it refers to (spec 35); irgen
    # emits the constant's literal in its place.
    const_refs: Dict[int, A.ConstDef] = field(default_factory=dict)
    # Enums with payloads (spec 87): id(FieldAccess | Call | CallValue |
    # CtorPattern) -> the enum and the variant's index, both where a value is
    # built and in patterns. For Some / None / Ok / Err patterns, id -> the
    # Option or Result type and 1 (Some, Ok) or 0.
    variant_refs: Dict[int, Tuple[T.Type, int]] = field(default_factory=dict)
    # Tuples (spec 37): id(Index on a tuple) -> normalised element index, and
    # (id(TupleAssign), position) -> type for targets that are declared.
    tuple_index: Dict[int, int] = field(default_factory=dict)
    unpack_decls: Dict[Tuple[int, int], T.Type] = field(default_factory=dict)
    # Closures (spec 71): id(LocalFunc | Lambda) -> what irgen needs.
    closures: Dict[int, ClosureInfo] = field(default_factory=dict)
    # id(Call) in local_fn_calls -> the type of the function value called.
    local_fn_call_types: Dict[int, T.Type] = field(default_factory=dict)


# Names of builtin functions. Spawning a builtin is an error, and a qualified
# call (`mod.name`) can never refer to a builtin.
BUILTIN_FUNCS: frozenset[str] = frozenset({
    "print", "len", "bytes_from_str", "str_from_bytes",
    "list_new", "list_push", "list_at", "list_at_opt",
    "tcp_listen", "tcp_accept", "read", "write", "close", "file_open",
    "sqrt", "floor", "ceil", "exp", "log", "sin", "cos", "fabs", "pow",
    "str_find", "str_slice", "str_starts_with", "str_from_int", "str_to_int",
    "int", "float", "str",
    "i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize",
    "checked_add", "checked_sub", "checked_mul", "saturating_add", "saturating_sub", "saturating_mul",
    "ptr_null", "ptr_is_null", "ptr_new", "ptr_load", "ptr_store", "ptr_load_volatile", "ptr_store_volatile",
    "ptr_add", "ptr_cast", "ptr_addr", "ptr_from_addr", "cstr", "str_from_cstr", "bytes_ptr", "bytes_from_ptr",
    "str_split", "str_join", "str_strip", "str_replace", "str_lower", "str_upper",
    "str_contains", "str_ends_with",
    "str_lstrip", "str_rstrip", "str_rfind",
    "dict_new", "dict_get", "dict_has", "dict_remove", "dict_keys", "dict_values",
    "sleep", "time_ms", "mono_ns",
    "rand_int", "rand_float", "rand_seed", "rand_bytes",
    "chan_new", "chan_send", "chan_recv", "chan_close",
    "await_all", "await_any",
    "cancel", "cancelled", "is_done", "await_timeout",
    "mutex_new", "mutex_lock", "mutex_unlock", "mutex_try_lock",
    "rwlock_new", "rwlock_lock_read", "rwlock_unlock_read", "rwlock_lock_write", "rwlock_unlock_write",
    "cond_new", "cond_wait", "cond_signal", "cond_broadcast",
    "os_args", "os_getenv", "os_setenv", "os_exit", "os_getcwd", "os_chdir",
    "dial", "listen", "accept", "open", "local_addr", "peer_addr",
    "last_error", "error_name", "error_message", "set_last_error",
    "write_all",
    "dial_timeout", "set_read_timeout", "set_write_timeout",
    "shutdown", "set_nodelay", "set_keepalive", "set_backlog",
    "signal_wait",
    "byte_at", "chr", "str_to_float", "str_from_byte",
    "fs_kind", "fs_size", "fs_mtime_ms", "fs_read_dir", "fs_rename", "fs_remove", "fs_mkdir",
    "proc_start", "proc_wait", "proc_kill",
    "gc_collect", "gc_heap_size",
    "assert_eq",
    "recv_from", "send_to",
    "enumerate", "zip", "dict_items",
    "bytes_from_list", "list_from_bytes",
    "panic",
    "unwrap", "expect", "unwrap_or", "map_err",
})

# What a freestanding program may define for the compiler (spec 131).
FREESTANDING_HOOKS: Dict[str, Tuple[List[T.Type], T.Type]] = {
    "rw_alloc": ([T.U64], T.PtrType(T.U8)),
    "rw_on_panic": ([T.PtrType(T.U8), T.U64], T.VOID),
}

# Builtins that give way to a function of the program with the same name, so
# that adding them did not change programs that already had one (spec 91).
_PAIRING = ("enumerate", "zip", "dict_items")
_PAYLOAD = ("unwrap", "expect", "unwrap_or", "map_err")
# Memory through C pointers (spec 129): name -> number of arguments.
_PTR_MEMORY = {"ptr_new": 1, "ptr_load": 1, "ptr_store": 2, "ptr_load_volatile": 1, "ptr_store_volatile": 2,
               "ptr_add": 2, "ptr_cast": 1, "ptr_addr": 1, "ptr_from_addr": 1}
_SHADOWABLE = frozenset({*_PAIRING, *_PAYLOAD, *_PTR_MEMORY, "bytes_from_list", "list_from_bytes", "panic"})

# Limits that stop a generic function that calls itself with other types each
# time (spec 108).
_MAX_INSTANCE_DEPTH = 64
_MAX_INSTANCE_NAME = 4000
_MAX_TYPE_NAME = 1000   # the same for a generic type that contains itself (spec 115)

# Overflow-aware arithmetic (spec 83): checked_* gives an Option, saturating_*
# the nearest value of the type.
_CHECKED_ARITH = frozenset({"checked_add", "checked_sub", "checked_mul"})
_SATURATING_ARITH = frozenset({"saturating_add", "saturating_sub", "saturating_mul"})

# Binary operators whose result has the type of their operands.
_INT_RESULT_OPS = frozenset({"+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"})


def _type_defs(mod: A.Module) -> List[Union[A.ClassDef, A.EnumDef]]:
    return [*mod.classes, *mod.enums]


def _ffi_type(t: T.Type) -> bool:
    return T.is_integer(t) or t is T.FLOAT or t is T.BOOL or isinstance(t, T.PtrType)


def _is_int_literal(e: A.Expr) -> bool:
    """An expression made only of integer literals (`3`, `-1`, `1 << 4`):
    it takes its type from the other operand or the context (spec 80)."""
    if isinstance(e, A.IntLit):
        return True
    if isinstance(e, A.UnaryOp) and e.op in ("-", "~"):
        return _is_int_literal(e.operand)
    if isinstance(e, A.BinOp) and e.op in _INT_RESULT_OPS:
        return _is_int_literal(e.left) and _is_int_literal(e.right)
    return False


def _needs_context(e: A.Expr) -> bool:
    """A literal of a compound type, which may not determine its own type
    (`[]`, `None`, `Ok(1)`): `==` types it from the other side (spec 88)."""
    return isinstance(e, (A.ListLit, A.DictLit, A.TupleLit, A.NoneExpr, A.SomeExpr, A.OkExpr, A.ErrExpr))


def _member_type(container: T.Type) -> Optional[T.Type]:
    """The type of `x` in `x in container`, or None if it has no members."""
    if isinstance(container, T.ListType):
        return container.elem
    if isinstance(container, T.DictType):
        return container.key
    if container is T.BYTES:
        return T.U8
    return T.STRING if container is T.STRING else None


def _because(ty: T.Type, part: T.Type) -> str:
    """Names the part of `ty` that an operation does not support."""
    return "" if part == ty else f": it contains `{part}`"


_DICT_BUILTINS = frozenset({
    "dict_new", "dict_get", "dict_has", "dict_remove", "dict_keys", "dict_values",
})

# Accepted argument types for the conversion builtins (spec 26).
_ALL_INTS: Tuple[T.Type, ...] = tuple(dict.fromkeys(T.INT_TYPE_NAMES.values()))
_CONVERSIONS: Dict[str, Tuple[Tuple[T.Type, ...], T.Type, str]] = {
    "float": (_ALL_INTS + (T.FLOAT,), T.FLOAT, "an integer or float"),
}
# `int(x)`, `u8(x)`, ...: between integer types the value is truncated or
# extended (wrapping like Rust's `as`); from float it truncates toward zero
# (spec 26, 73).
for _name, _ity in T.INT_TYPE_NAMES.items():
    _CONVERSIONS[_name] = (_ALL_INTS + (T.FLOAT, T.BOOL), _ity, "an integer, float or bool")

# Fixed signatures (parameter types, return type) for builtins that need no
# special-casing beyond argument count and type checks. See spec 18.
_PTR_U8 = T.PtrType(T.U8)
SIMPLE_BUILTIN_SIGS: Dict[str, Tuple[Tuple[T.Type, ...], T.Type]] = {
    # C interop (spec 81)
    "cstr": ((T.STRING,), _PTR_U8),
    "str_from_cstr": ((_PTR_U8,), T.STRING),
    "bytes_ptr": ((T.BYTES,), _PTR_U8),
    "bytes_from_ptr": ((_PTR_U8, T.INT), T.BYTES),
    # spec 94
    "bytes_from_list": ((T.list_of(T.U8),), T.BYTES),
    "list_from_bytes": ((T.BYTES,), T.list_of(T.U8)),
    "str_find": ((T.STRING, T.STRING), T.INT),
    "str_slice": ((T.STRING, T.INT, T.INT), T.STRING),
    "str_starts_with": ((T.STRING, T.STRING), T.BOOL),
    "str_from_int": ((T.INT,), T.STRING),
    "str_to_int": ((T.STRING,), T.OPTION_INT),
    # spec 28
    "str_split": ((T.STRING, T.STRING), T.list_of(T.STRING)),
    "str_join": ((T.list_of(T.STRING), T.STRING), T.STRING),
    "str_strip": ((T.STRING,), T.STRING),
    "str_replace": ((T.STRING, T.STRING, T.STRING), T.STRING),
    "str_lower": ((T.STRING,), T.STRING),
    "str_upper": ((T.STRING,), T.STRING),
    "str_contains": ((T.STRING, T.STRING), T.BOOL),
    "str_ends_with": ((T.STRING, T.STRING), T.BOOL),
    # spec 55
    "str_lstrip": ((T.STRING,), T.STRING),
    "str_rstrip": ((T.STRING,), T.STRING),
    "str_rfind": ((T.STRING, T.STRING), T.INT),
    # spec 39
    "sleep": ((T.INT,), T.VOID),
    "time_ms": ((), T.INT),
    "mono_ns": ((), T.INT),
    # spec 43
    "rand_int": ((T.INT, T.INT), T.INT),
    "rand_float": ((), T.FLOAT),
    "rand_seed": ((T.INT,), T.VOID),
    "rand_bytes": ((T.INT,), T.BYTES),
    # spec 46
    "mutex_new": ((), T.MUTEX),
    "mutex_lock": ((T.MUTEX,), T.VOID),
    "mutex_unlock": ((T.MUTEX,), T.VOID),
    "mutex_try_lock": ((T.MUTEX,), T.BOOL),
    # spec 76
    "rwlock_new": ((), T.RWLOCK),
    "rwlock_lock_read": ((T.RWLOCK,), T.VOID),
    "rwlock_unlock_read": ((T.RWLOCK,), T.VOID),
    "rwlock_lock_write": ((T.RWLOCK,), T.VOID),
    "rwlock_unlock_write": ((T.RWLOCK,), T.VOID),
    "cond_new": ((), T.CONDVAR),
    "cond_wait": ((T.CONDVAR, T.MUTEX), T.VOID),
    "cond_signal": ((T.CONDVAR,), T.VOID),
    "cond_broadcast": ((T.CONDVAR,), T.VOID),
    # spec 40
    "os_args": ((), T.list_of(T.STRING)),
    "os_getenv": ((T.STRING,), T.option_of(T.STRING)),
    "os_setenv": ((T.STRING, T.STRING), T.BOOL),
    "os_exit": ((T.INT,), T.VOID),
    "panic": ((T.STRING,), T.VOID),
    "os_getcwd": ((), T.STRING),
    "os_chdir": ((T.STRING,), T.BOOL),
    # spec 50
    "dial": ((T.STRING,), T.INT),
    "listen": ((T.STRING,), T.INT),
    "accept": ((T.INT,), T.INT),
    "open": ((T.STRING, T.STRING), T.INT),
    "local_addr": ((T.INT,), T.STRING),
    "peer_addr": ((T.INT,), T.STRING),
    # spec 51
    "last_error": ((), T.INT),
    "error_name": ((T.INT,), T.STRING),
    "error_message": ((T.INT,), T.STRING),
    "set_last_error": ((T.INT,), T.VOID),
    # spec 52
    "write_all": ((T.INT, T.BYTES), T.INT),
    # spec 53
    "dial_timeout": ((T.STRING, T.INT), T.INT),
    "set_read_timeout": ((T.INT, T.INT), T.VOID),
    "set_write_timeout": ((T.INT, T.INT), T.VOID),
    # spec 56
    "shutdown": ((T.INT, T.STRING), T.INT),
    "set_nodelay": ((T.INT, T.BOOL), T.INT),
    "set_keepalive": ((T.INT, T.BOOL), T.INT),
    "set_backlog": ((T.INT, T.INT), T.INT),
    # spec 57
    "signal_wait": ((T.list_of(T.STRING),), T.STRING),
    # spec 58
    "byte_at": ((T.STRING, T.INT), T.INT),
    "chr": ((T.INT,), T.STRING),
    "str_to_float": ((T.STRING,), T.option_of(T.FLOAT)),
    "str_from_byte": ((T.INT,), T.STRING),  # spec 62
    # spec 59
    "fs_kind": ((T.STRING,), T.STRING),
    "fs_size": ((T.STRING,), T.INT),
    "fs_mtime_ms": ((T.STRING,), T.INT),
    "fs_read_dir": ((T.STRING,), T.list_of(T.STRING)),
    "fs_rename": ((T.STRING, T.STRING), T.INT),
    "fs_remove": ((T.STRING,), T.INT),
    "fs_mkdir": ((T.STRING,), T.INT),
    # spec 61
    "proc_start": ((T.list_of(T.STRING),), T.list_of(T.INT)),
    "proc_wait": ((T.INT,), T.INT),
    "proc_kill": ((T.INT, T.STRING), T.INT),
    # spec 69
    "recv_from": ((T.INT, T.INT), T.TupleType([T.BYTES, T.STRING])),
    "send_to": ((T.INT, T.BYTES, T.STRING), T.INT),
    # spec 67
    "gc_collect": ((), T.VOID),
    "gc_heap_size": ((), T.INT),
}


BUILTIN_TYPES: Dict[str, T.Type] = {
    **T.INT_TYPE_NAMES,
    "float": T.FLOAT,
    "bool": T.BOOL,
    "string": T.STRING,
    "Bytes": T.BYTES,
    "Mutex": T.MUTEX,
    "RWLock": T.RWLOCK,
    "CondVar": T.CONDVAR,
    "List[int]": T.LIST_INT,
    "Option[int]": T.OPTION_INT,
    "Result[int, int]": T.RESULT_INT_INT,
    "void": T.VOID,
}


class _TooManyErrors(Exception):
    """MAX_ERRORS errors were recorded and there is another one (spec 84)."""


class _PhaseFailed(Exception):
    """A phase of the analysis ended with errors (spec 84)."""


class Sema:
    def __init__(self, program: LoadedProgram, filename: str, require_main: bool = True,
                 cell: Optional[Cell] = None,
                 checked_before: Optional[Mapping[Optional[str], List[Diagnostic]]] = None) -> None:
        self.program = program
        # Modules whose function bodies need no check, and the warnings that
        # checking them gave (spec 126).
        self._checked_before = checked_before or {}
        self._cell = cell
        self._require_main = require_main
        self.filename = filename
        # The entry file; `filename` tracks the module currently being checked
        # so diagnostics from an imported module name that module's file.
        self._root_filename = filename
        self.result = SemaResult(filename=filename, functions={})
        # Errors found so far (spec 84); analyze() raises them together.
        self._errors: List[Diagnostic] = []
        # Depth of enclosing loops; break/continue are only valid when > 0.
        # One entry per enclosing loop: whether a `break` that leaves it was seen.
        self._loops: List[bool] = []
        # ids of IntLits directly under unary `-` (their range check is negated).
        self._negated_lits: set = set()
        self._in_defer = 0   # > 0 while checking a deferred statement
        # Closures being checked, innermost last (spec 71).
        self._closure_stack: List[_ClosureCtx] = []
        self._closure_counter = 0
        # Generic functions (spec 108): the type parameters in scope; the
        # definitions as they were before checking, which changes them; and the
        # instances to check, and the one being checked.
        self._type_vars: Dict[str, T.Type] = {}
        self._generics: Dict[FuncKey, A.FuncDef] = {}
        self._bounds: Dict[FuncKey, Dict[str, T.TypeVar]] = {}
        self._pending_instances: List[_Instance] = []
        self._instance: Optional[_Instance] = None
        # Traits (spec 109): the ones of each module, with the imported ones;
        # `trait_map` is the current one. The methods that impls give to types
        # other than records, which keep theirs in ClassType.methods. The type
        # that the method of an impl is for, by id of its FuncDef.
        self._traits_by_module: Dict[Optional[str], Dict[str, T.Trait]] = {}
        self.trait_map: Dict[str, T.Trait] = {}
        self._impl_methods: Dict[T.Type, Dict[str, FuncKey]] = {}
        self._impl_types: Dict[int, T.Type] = {}
        # Each impl with its module, trait, and type.
        self._impls: List[Tuple[Optional[str], A.ImplDef, T.Trait, T.Type]] = []
        # Function / closure bodies being checked, innermost last (spec 73).
        self._frames: List[_Frame] = []
        self._match_values: List[_MatchValue] = []
        # Type aliases (name -> resolved concrete Type), one map per module, with
        # the imported ones (spec 100); `type_alias_map` is the current one.
        self._aliases_by_module: Dict[Optional[str], Dict[str, T.Type]] = {}
        self.type_alias_map: Dict[str, T.Type] = {}
        # Record types per module (spec 20); `class_map` is the current one.
        # Enums (spec 77) share these tables: a type name is a class or an enum.
        self._classes_by_module: Dict[Optional[str], Dict[str, _UserType]] = {}
        self.class_map: Dict[str, _UserType] = {}
        # Constants per module (local name -> (definition, type)), spec 35.
        self._consts_by_module: Dict[Optional[str], Dict[str, Tuple[A.ConstDef, T.Type]]] = {}
        self.const_map: Dict[str, Tuple[A.ConstDef, T.Type]] = {}
        # id(ConstDef) -> the module that defines it and the declared type; and
        # the constants being computed, and those that could not be (spec 97).
        self._const_home: Dict[int, Tuple[Optional[str], T.Type]] = {}
        self._const_active: set = set()
        self._const_failed: set = set()
        # id(expr) -> the type it takes from context: list_new() / [] (spec 22,
        # 29) and None / Some / Ok / Err (spec 30).
        self._type_hints: Dict[int, T.Type] = {}
        # Import qualifier -> real module, per module; `_import_env` is the
        # current one. Built before any type is resolved so `mod.Class`
        # type names work in signatures and fields.
        self._import_envs: Dict[Optional[str], Dict[str, str]] = {}
        # The module currently being collected/checked. None = entry (root).
        self.current_module: Optional[str] = None
        # Dict types met before the enum payloads are known, to check after
        # that: (module, type expression, key). None once keys can be checked.
        self._undecided_keys: Optional[List[Tuple[Optional[str], A.TypeDict, T.Type]]] = []
        # The same for the type arguments of generic types (spec 115).
        self._undecided_types: Optional[List[Tuple[Optional[str], A.TypeName, _UserType]]] = []
        # Qualifiers visible to the current module via `import`/`import as`:
        # visible name -> real module name. `import x` -> {x: x}; `import x as m`
        # -> {m: x}. A qualified call `q.f()` is valid only for a `q` in here.
        self._import_env: Dict[str, str] = {}
        # Names brought into the current module via `from x import y [as w]`:
        # local name -> resolved (module, name). PR2.
        self._from_env: Dict[str, FuncKey] = {}
        # All (module, A.Module) pairs in load order: entry first, then imports.
        self._all_modules: List[Tuple[Optional[str], A.Module]] = [
            (None, program.root)
        ] + [(name, mod) for name, mod in program.modules.items()]

    def _enter_module(self, mod_name: Optional[str]) -> None:
        """Make `mod_name` the module whose names, aliases, and file are in scope."""
        self.current_module = mod_name
        self.type_alias_map = self._aliases_by_module.setdefault(mod_name, {})
        self.class_map = self._classes_by_module.setdefault(mod_name, {})
        self.trait_map = self._traits_by_module.setdefault(mod_name, {})
        self.const_map = self._consts_by_module.setdefault(mod_name, {})
        self._import_env = self._import_envs.get(mod_name, {})
        if mod_name is None:
            self.filename = self._root_filename
        else:
            self.filename = self.program.paths.get(mod_name, self._root_filename)

    def _is_never(self, ty: A.TypeExpr) -> bool:
        """Whether `ty` is the builtin `Never` (spec 95) and not a type of the
        program with that name."""
        return (isinstance(ty, A.TypeName) and ty.module is None and ty.name == "Never"
                and ty.name not in self.type_alias_map and ty.name not in self.class_map)

    def _resolve_type(self, ty: A.TypeExpr) -> T.Type:
        if isinstance(ty, A.TypeName):
            return self._apply_type(ty, self._named_type(ty))
        return self._resolve_compound(ty)

    def _apply_type(self, ty: A.TypeName, found: T.Type) -> T.Type:
        """`found`, which `ty` names, with the type arguments in `ty` (spec 115)."""
        params = found.params if isinstance(found, (T.ClassType, T.EnumType)) else []
        if len(ty.args) != len(params):
            if not params:
                message, hint = f"`{found}` takes no type arguments", None
            else:
                message = f"`{found}` needs {len(params)} type argument{'s' * (len(params) > 1)}, got {len(ty.args)}"
                hint = f"write `{found}[{', '.join(p.name for p in params)}]` with a type for each parameter"
            raise CompileError(Diagnostic(self.filename, ty.line, ty.col, len(ty.module or ty.name), message, help=hint))
        if not params:
            return found
        assert isinstance(found, (T.ClassType, T.EnumType))
        args = [self._resolve_type(a) for a in ty.args]
        if T.VOID in args:
            raise CompileError(Diagnostic(
                self.filename, ty.line, ty.col, len(ty.module or ty.name), "a type argument cannot be void"))
        applied = found.apply(args)
        if self._undecided_types is not None:
            self._undecided_types.append((self.current_module, ty, applied))
        else:
            self._require_bounds(applied, ty.line, ty.col, len(ty.name))
        return applied

    def _require_bounds(self, ty: _UserType, line: int, col: int, length: int) -> None:
        assert ty.template is not None
        for p, arg in zip(ty.template.params, ty.args, strict=True):
            for trait in p.bounds:
                self._require_trait(arg, trait, p.name, str(ty.template), line, col, length)

    def _named_type(self, ty: A.TypeName) -> T.Type:
        if ty.module is not None:
            return self._qualified_type(ty.module, ty.name, ty.line, ty.col)
        if ty.name in self._type_vars:
            return self._type_vars[ty.name]
        if ty.name in BUILTIN_TYPES:
            return BUILTIN_TYPES[ty.name]
        if ty.name in self.type_alias_map:
            return self.type_alias_map[ty.name]
        if ty.name in self.class_map:
            return self.class_map[ty.name]
        if self._is_never(ty):
            raise CompileError(Diagnostic(
                self.filename, ty.line, ty.col, len(ty.name),
                "`Never` can only be the return type of a top-level function or a method",
            ))
        if ty.name in self.trait_map or ty.name in T.BUILTIN_TRAITS:
            raise CompileError(Diagnostic(
                self.filename, ty.line, ty.col, len(ty.name), f"`{ty.name}` is a trait, not a type",
                help=f"use a type parameter: `def f[T: {ty.name}](x: T)`",
            ))
        raise CompileError(Diagnostic(
            self.filename, ty.line, ty.col, len(ty.name), f"unknown type: {ty.name}",
            help=did_you_mean(ty.name, [*self._type_vars, *BUILTIN_TYPES, *self.type_alias_map, *self.class_map]),
        ))

    def _resolve_compound(self, ty: A.TypeExpr) -> T.Type:
        if isinstance(ty, A.TypePtr):
            return T.PtrType(self._resolve_type(ty.elem))
        if isinstance(ty, A.TypeChannel):
            elem = self._resolve_type(ty.elem)
            if elem is T.VOID:
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 7,
                                              "Channel element type cannot be void"))
            return T.ChannelType(elem)
        if isinstance(ty, A.TypeTuple):
            elems = [self._resolve_type(e) for e in ty.elems]
            if any(e is T.VOID for e in elems):
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 5,
                                              "tuple elements cannot be void"))
            return T.TupleType(elems)
        if isinstance(ty, A.TypeDict):
            key, value = self._resolve_type(ty.key), self._resolve_type(ty.value)
            if self._undecided_keys is not None:
                self._undecided_keys.append((self.current_module, ty, key))
            else:
                self._require_hashable(key, ty.line, ty.col, 4)
            if value is T.VOID:
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 4,
                                              "Dict values cannot be void"))
            return T.DictType(key, value)
        if isinstance(ty, A.TypeOption):
            inner = self._resolve_type(ty.inner)
            if inner is T.VOID:
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 6,
                                              "Option payload cannot be void"))
            return T.option_of(inner)
        if isinstance(ty, A.TypeResult):
            ok, err = self._resolve_type(ty.ok), self._resolve_type(ty.err)
            if ok is T.VOID or err is T.VOID:
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 6,
                                              "Result payloads cannot be void"))
            return T.result_of(ok, err)
        if isinstance(ty, A.TypeList):
            elem = self._resolve_type(ty.elem)
            if elem is T.VOID:
                raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 4,
                                              "List element type cannot be void"))
            return T.list_of(elem)
        if isinstance(ty, A.TypeCallable):
            params: List[T.Type] = []
            for p in ty.params:
                pt = self._resolve_type(p)
                if pt is T.VOID:
                    raise CompileError(Diagnostic(self.filename, ty.line, ty.col, 8,
                                                  "Callable parameter type cannot be void"))
                params.append(pt)
            return T.FunctionType(params, self._resolve_type(ty.ret))
        if isinstance(ty, A.TypeFuture):
            inner = self._resolve_type(ty.inner)
            if inner is T.VOID:
                return T.FutureType(T.VOID)
            return T.FutureType(inner)
        raise CompileError(Diagnostic(self.filename, 0, 0, 1,
                                      "internal: unknown type expr"))

    # ---------- entry ----------
    def analyze(self) -> SemaResult:
        """Check the whole program. Errors are collected (spec 84) and raised
        together in one CompileError."""
        truncated = False
        try:
            self._analyze()
        except _TooManyErrors:
            truncated = True
        except _PhaseFailed:
            pass
        except Exception:
            # Checking goes on after an error on a best-effort basis; if that
            # trips over something, the errors found so far are what matters.
            if not self._errors:
                raise
        if self._errors:
            raise CompileError(*self._errors, truncated=truncated)
        return self.result

    def _record(self, err: CompileError) -> None:
        """Keep an error for the final report, unless it only follows from an
        earlier one or repeats it."""
        d = err.diagnostic
        d = self._explain_type_params(d)
        if T.ERROR_NAME in d.message or T.ERROR_NAME in (d.help or "") or d in self._errors:
            return
        if len(self._errors) == MAX_ERRORS:
            raise _TooManyErrors()
        self._errors.append(d)

    def _explain_type_params(self, d: Diagnostic) -> Diagnostic:
        """In a generic function (spec 108), say what a type parameter that an
        error is about means, or which types the function was compiled for."""
        if self._instance is not None:
            shown = self._instance.key[1]
            shown = shown if len(shown) <= 80 else shown[:77] + "..."
            note = f"in `{shown}`, needed at {self._instance.origin}"
            return d if note in d.notes else replace(d, notes=[*d.notes, note])
        if d.help is None:
            for name, var in self._type_vars.items():
                if isinstance(var, T.TypeVar) and re.search(rf"`[^`]*\b{name}\b[^`]*`", d.message):
                    if name == "Self":
                        return replace(d, help=f"`Self` stands for any type that implements `{var.bounds[0]}`")
                    which = " + ".join(f"`{t}`" for t in var.bounds)
                    return replace(d, help=(
                        f"`{name}` stands for any type" + (f" that implements {which}" if which else "")
                        + f"; a trait allows more, such as `[{name}: Show]` for print and str, `Eq` for ==, "
                          "`Ord` for <, and `Hashable` for Dict keys"))
        return d

    # ---------- other places an error is about (spec 118) ----------
    def _label(self, module: Optional[str], node: Any, length: int, text: str) -> Label:
        """`text` at `node`, a node of `module` with a line and a column."""
        file = self._root_filename if module is None else self.program.paths.get(module, self._root_filename)
        return Label(file, node.line, node.col, length, text)

    def _first_defined(self, mod: A.Module, again: Any) -> List[Label]:
        """Where `mod` has another definition with the name of `again`."""
        first = min((d for d in _definitions(mod) if d.name == again.name and d is not again),
                    key=lambda d: d.line, default=None)
        return [self._label(self.current_module, first, 1, "also defined here")] if first else []

    def _declared(self, fn: A.FuncDef, name: str) -> List[Label]:
        """Where the local `name` of the function being checked was declared,
        if that is known: patterns do not have a place of their own."""
        for frame in reversed(self._frames):
            for decl, line, col in reversed(frame.decls):
                if decl == name:
                    return [Label(self.filename, line, col, len(name), "declared here")]
        if self._closure_stack:
            return []
        return [self._label(self.current_module, p, len(name), "declared here") for p in fn.params if p.name == name]

    @contextmanager
    def _recovering(self) -> Iterator[None]:
        """Record a CompileError raised in the block and carry on after it."""
        try:
            yield
        except CompileError as e:
            self._record(e)

    def _end_phase(self) -> None:
        """Later phases build on the declarations of this one: if any is
        broken, they would only report its consequences."""
        if self._errors:
            raise _PhaseFailed()

    def _analyze(self) -> None:
        # Phase 0: resolve top-level type aliases.
        # Aliases are resolved in declaration order, so an alias may refer to
        # an earlier alias (e.g. `type A = int; type B = A`). Forward
        # references are not supported in this minimal implementation.
        # Built-in type names (int, Bytes, List, ...) are lexer keywords, so
        # they can never appear as an alias name (the parser requires IDENT).
        # Hence no built-in-shadowing check is needed here.
        # Record names first, so aliases and fields may refer to any class
        # of the module (spec 20).
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for cdef in mod.classes:
                with self._recovering():
                    if cdef.name in self.class_map:
                        raise CompileError(Diagnostic(
                            self.filename, cdef.line, cdef.col, len(cdef.name),
                            f"duplicate class: {cdef.name}", labels=self._first_defined(mod, cdef),
                        ))
                    if cdef.name in BUILTIN_FUNCS:
                        raise CompileError(Diagnostic(
                            self.filename, cdef.line, cdef.col, len(cdef.name),
                            f"class name `{cdef.name}` collides with a builtin",
                        ))
                    self.class_map[cdef.name] = T.ClassType(cdef.name, mod_name)
            for edef in mod.enums:
                with self._recovering():
                    if edef.name in self.class_map:
                        raise CompileError(Diagnostic(
                            self.filename, edef.line, edef.col, len(edef.name),
                            f"duplicate type: {edef.name}", labels=self._first_defined(mod, edef),
                        ))
                    if edef.name in BUILTIN_FUNCS:
                        raise CompileError(Diagnostic(
                            self.filename, edef.line, edef.col, len(edef.name),
                            f"enum name `{edef.name}` collides with a builtin",
                        ))
                    if not edef.variants:
                        raise CompileError(Diagnostic(
                            self.filename, edef.line, edef.col, len(edef.name),
                            f"enum {edef.name} has no variants",
                        ))
                    self.class_map[edef.name] = T.EnumType(edef.name, mod_name, edef.variants)
            for tdef in mod.traits:
                with self._recovering():
                    if tdef.name in self.class_map or tdef.name in self.trait_map:
                        raise CompileError(Diagnostic(
                            self.filename, tdef.line, tdef.col, 5,
                            f"`{tdef.name}` is already a type or a trait", labels=self._first_defined(mod, tdef),
                        ))
                    trait = self.trait_map[tdef.name] = T.Trait(tdef.name, mod_name)
                    for decl in tdef.methods:
                        trait.methods[decl.name.split(".", 1)[1]] = (mod_name, decl.name)

        self._end_phase()

        # Import qualifiers, and classes brought in by `from x import C`.
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            with self._recovering():
                self._require_public_imports(mod)
                self._import_envs[mod_name] = self._build_import_env(mod)
                self._bind_imported_classes(mod)
                self._bind_imported_traits(mod)
        self._end_phase()
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for gdef in _type_defs(mod):
                with self._recovering():
                    self.class_map[gdef.name].params = [*self._declare_type_params(gdef.type_params).values()]
        self._end_phase()

        modules = dict(self._all_modules)
        visited: set = set()

        def resolve_aliases(mod_name: Optional[str]) -> None:
            """Imported modules first: an alias may be made of theirs. The
            loader has rejected import cycles."""
            if mod_name in visited:
                return
            visited.add(mod_name)
            mod = modules[mod_name]
            for imp in mod.imports:
                resolve_aliases(imp.module)
            self._enter_module(mod_name)
            with self._recovering():
                self._bind_imported_aliases(mod)
            for alias in mod.type_aliases:
                with self._recovering():
                    if alias.name in self.class_map:
                        raise CompileError(Diagnostic(
                            self.filename, alias.line, alias.col, len(alias.name),
                            f"`{alias.name}` is already a class", labels=self._first_defined(mod, alias),
                        ))
                    if alias.name in self.type_alias_map:
                        raise CompileError(Diagnostic(
                            self.filename, alias.line, alias.col, len(alias.name),
                            f"duplicate type alias: {alias.name}", labels=self._first_defined(mod, alias),
                        ))
                    self.type_alias_map[alias.name] = T.ERROR   # if the next line fails
                    self.type_alias_map[alias.name] = self._resolve_type(alias.target)

        for mod_name, _ in self._all_modules:
            resolve_aliases(mod_name)
        self._end_phase()

        # Which type implements which trait (spec 109).
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for impl in mod.impls:
                with self._recovering():
                    self._impls.append((mod_name, impl, *self._declare_impl(impl)))

        # Record fields, now that every class and alias name is known.
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for cdef in mod.classes:
                with self._recovering():
                    cls = self.class_map[cdef.name]
                    assert isinstance(cls, T.ClassType)
                    self._type_vars = {p.name: p for p in cls.params}
                    for fdecl in cdef.fields:
                        if cls.field_index(fdecl.name) is not None:
                            raise CompileError(Diagnostic(
                                self.filename, fdecl.line, fdecl.col, len(fdecl.name),
                                f"duplicate field `{fdecl.name}` in class {cdef.name}",
                            ))
                        fty = self._resolve_type(fdecl.type_expr)
                        if fty is T.VOID:
                            raise CompileError(Diagnostic(
                                self.filename, fdecl.line, fdecl.col, len(fdecl.name),
                                f"field `{fdecl.name}` cannot be void",
                            ))
                        cls.fields.append((fdecl.name, fty))
                    for m in [*cdef.methods, *cdef.statics]:
                        if cls.field_index(m) is not None:
                            raise CompileError(Diagnostic(
                                self.filename, cdef.line, cdef.col, len(cdef.name),
                                f"`{m}` is both a field and a method of {cdef.name}",
                            ))
                        (cls.methods if m in cdef.methods else cls.statics)[m] = (mod_name, f"{cdef.name}.{m}")
            for edef in mod.enums:
                ety = self.class_map[edef.name]
                assert isinstance(ety, T.EnumType)
                self._type_vars = {p.name: p for p in ety.params}
                for i, types in enumerate(edef.payloads):
                    with self._recovering():
                        for te in types:
                            pt = self._resolve_type(te)
                            if pt is T.VOID:
                                raise CompileError(Diagnostic(
                                    self.filename, *edef.variant_pos[i], len(edef.variants[i]),
                                    f"variant `{edef.variants[i]}` cannot carry void",
                                ))
                            ety.payloads[i].append(pt)
            self._type_vars = {}
        self._end_phase()
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for gdef in _type_defs(mod):
                with self._recovering():
                    self._require_finite(self.class_map[gdef.name], gdef)
        self._end_phase()

        for mod_name, impl, _, ty in self._impls:
            self._enter_module(mod_name)
            with self._recovering():
                self._bind_impl_methods(impl, ty)
        self._end_phase()

        # Whether an enum can be a Dict key depends on its payloads.
        undecided, self._undecided_keys = self._undecided_keys or [], None
        for mod_name, dict_ty, key in undecided:
            self._enter_module(mod_name)
            with self._recovering():
                self._require_hashable(key, dict_ty.line, dict_ty.col, 4)
        applied, self._undecided_types = self._undecided_types or [], None
        for mod_name, name, user_ty in applied:
            self._enter_module(mod_name)
            with self._recovering():
                self._require_bounds(user_ty, name.line, name.col, len(name.module or name.name))
        self._end_phase()

        # Module constants (spec 35): types are known now; imported constants
        # are bound after every module's own constants are registered.
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for cdef in mod.constants:
                with self._recovering():
                    self._register_const(cdef, mod)
        self._end_phase()
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            with self._recovering():
                self._bind_imported_consts(mod)
        self._end_phase()
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for cdef in mod.constants:
                with self._recovering():
                    self._const_value(cdef)
        self._end_phase()

        # Default values of record fields (spec 98).
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for cls_def in mod.classes:
                cls = self.class_map[cls_def.name]
                assert isinstance(cls, T.ClassType)
                for fdecl, (_, fty) in zip(cls_def.fields, cls.fields, strict=True):
                    if fdecl.default is None:
                        continue
                    with self._recovering():
                        cls.defaults[fdecl.name] = fdecl.default = self._fold_default(
                            fdecl.default, fty, fdecl.name, fdecl.line, fdecl.col)

        # First pass: collect signatures across all modules, keyed by
        # (module, name). Same-named functions in different modules coexist.
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            for fn in [*mod.functions, *(m for t in mod.traits for m in t.methods)]:
                with self._recovering():
                    key: FuncKey = (mod_name, fn.name)
                    if fn.name in self.class_map:
                        raise CompileError(Diagnostic(
                            self.filename, fn.line, fn.col, len(fn.name),
                            f"`{fn.name}` is already "
                            + ("an enum" if isinstance(self.class_map[fn.name], T.EnumType) else "a class"),
                            labels=self._first_defined(mod, fn),
                        ))
                    if fn.name in T.INT_TYPE_NAMES:
                        raise CompileError(Diagnostic(
                            self.filename, fn.line, fn.col, len(fn.name),
                            f"`{fn.name}` is an integer type and its conversion function; "
                            "a function cannot use this name",
                        ))
                    if key in self.result.functions:
                        raise CompileError(Diagnostic(
                            self.filename, fn.line, fn.col, len(fn.name),
                            f"duplicate function: {fn.name}", labels=self._first_defined(mod, fn),
                        ))
                    if fn.extern_symbol is not None and (fn.extern_symbol == "main"
                                                         or fn.extern_symbol.startswith("rw_")
                                                         and fn.extern_symbol not in FREESTANDING_HOOKS):
                        raise CompileError(Diagnostic(
                            self.filename, fn.line, fn.col, len(fn.name),
                            f"C symbol `{fn.extern_symbol}` is reserved by the rw runtime",
                        ))
                    if fn.extern_symbol is not None and fn.name in BUILTIN_FUNCS:
                        raise CompileError(Diagnostic(
                            self.filename, fn.line, fn.col, len(fn.name),
                            f"`{fn.name}` is a builtin; give the extern function another name",
                            help=f'keep the C symbol with `as`: `extern "c" def c_{fn.name}(...) -> ... as "{fn.name}"`',
                        ))
                    self._type_vars = self._types_in_scope(fn)
                    params: List[Tuple[str, T.Type]] = []
                    seen: set[str] = set()
                    for p in fn.params:
                        if p.name in seen:
                            raise CompileError(Diagnostic(
                                self.filename, p.line, p.col, len(p.name),
                                f"duplicate parameter: {p.name}",
                            ))
                        seen.add(p.name)
                        pt = self._resolve_type(p.type_expr)
                        if p.default is not None:
                            p.default = self._fold_default(p.default, pt, p.name, p.line, p.col)
                        if pt is T.VOID:
                            raise CompileError(Diagnostic(
                                self.filename, p.line, p.col, len(p.name),
                                "parameter type cannot be void",
                            ))
                        params.append((p.name, pt))
                    never = self._is_never(fn.return_type)
                    rt = T.VOID if never else self._resolve_type(fn.return_type)
                    if fn.extern_symbol is not None:
                        self._check_extern_types(fn, params, rt)
                    if fn.asm is not None:
                        assembly.check(fn, params, rt, self.filename)
                    self.result.functions[key] = FuncSig(fn.name, params, rt, fn, mod_name, never)
                    if fn.type_params:
                        if "." not in fn.name:   # a method has those of its class
                            self._require_inferable(fn, params, rt)
                        self._bounds[(mod_name, fn.name)] = {
                            n: v for n, v in self._type_vars.items() if isinstance(v, T.TypeVar)}
                    if fn.type_params or fn.body and "Self" in self._type_vars and id(fn) not in self._impl_types:
                        self._generics[(mod_name, fn.name)] = copy.deepcopy(fn)
                self._type_vars = {}

        self._end_phase()

        for mod_name, impl, trait, ty in self._impls:
            self._enter_module(mod_name)
            with self._recovering():
                self._check_impl(impl, trait, ty)
        self._end_phase()

        # main is required, in the entry module only.
        # The function bodies are checked even if it is missing or wrong.
        self._enter_module(None)
        with self._recovering():
            if (None, "main") not in self.result.functions:
                if self._require_main:
                    raise CompileError(Diagnostic(
                        self.filename, 1, 1, 1,
                        "every rw program must define `def main() -> int`",
                    ))
                main_sig = None
            else:
                main_sig = self.result.functions[(None, "main")]
            if main_sig is not None and main_sig.params:
                raise CompileError(Diagnostic(
                    self.filename, main_sig.node.line, main_sig.node.col, 4,
                    "main must take no parameters",
                ))
            if main_sig is not None and main_sig.return_type is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, main_sig.node.line, main_sig.node.col, 4,
                    "main must return int",
                ))

        from_envs: Dict[Optional[str], Dict[str, FuncKey]] = {}
        # Second pass: check each function body, module by module, so that
        # `current_module` / visible imports / from-bindings are scoped correctly.
        for mod_name, mod in self._all_modules:
            self._enter_module(mod_name)
            try:
                self._from_env = self._build_from_env(mod_name, mod)
            except CompileError as e:
                self._record(e)
                continue   # its functions would only report the missing names
            from_envs[mod_name] = self._from_env
            if mod_name in self._checked_before:
                self.result.warnings += self._checked_before[mod_name]
                continue
            defaults = [m for t in mod.traits for m in t.methods if m.name.split(".", 1)[1] not in t.required]
            for fn in mod.functions + defaults:
                with self._recovering():
                    self._type_vars = self._types_in_scope(fn)
                    self._check_func(fn)
                self._type_vars = {}
        self._end_phase()

        # The generic functions, for the types they are used with (spec 108).
        # Checking one may ask for more.
        while self._pending_instances:
            inst = self._instance = self._pending_instances.pop()
            self._enter_module(inst.key[0])
            self._from_env = from_envs[inst.key[0]]
            self._type_vars = inst.types
            shown = len(self.result.warnings)
            with self._recovering():
                self._check_func(self.result.functions[inst.key].node)
            del self.result.warnings[shown:]   # the definition has given them
        self._instance, self._type_vars = None, {}
        self._end_phase()

        self._enter_module(None)

    # ---------- traits (spec 109) ----------
    def _bind_imported_traits(self, mod: A.Module) -> None:
        """`from x import Shape [as S]` where Shape is a trait of x."""
        for imp in mod.imports:
            src = self._traits_by_module.get(imp.module, {})
            for src_name, alias in imp.names or []:
                trait = src.get(src_name)
                if trait is None or trait.module != imp.module:
                    continue
                local = alias or src_name
                if local in self.class_map or local in self.trait_map or any(f.name == local for f in mod.functions):
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"imported name `{local}` collides with a local function or type",
                    ))
                self.trait_map[local] = trait

    def _resolve_trait(self, name: A.TypeName) -> T.Trait:
        if name.module is not None:
            if name.module not in self._import_env:
                raise CompileError(Diagnostic(
                    self.filename, name.line, name.col, len(name.module),
                    f"module '{name.module}' is not imported here",
                ))
            real = self._import_env[name.module]
            self._require_public(real, name.name, name.line, name.col, len(name.module) + 1 + len(name.name))
            known = self._traits_by_module.get(real, {})
        else:
            known = {**T.BUILTIN_TRAITS, **self.trait_map}
        if name.name not in known:
            raise CompileError(Diagnostic(
                self.filename, name.line, name.col, len(name.module or name.name),
                f"unknown trait: {name.name}", help=did_you_mean(name.name, [*known]),
            ))
        return known[name.name]

    def _declare_impl(self, impl: A.ImplDef) -> Tuple[T.Trait, T.Type]:
        """Resolve the names of an impl and record it, before its methods."""
        def fail(message: str, hint: Optional[str] = None) -> CompileError:
            return CompileError(Diagnostic(self.filename, impl.line, impl.col, 4, message, help=hint))
        trait, ty = self._resolve_trait(impl.trait), self._resolve_type(impl.type_expr)
        if trait in T.BUILTIN_TRAITS.values():
            raise fail(f"`{trait}` is a builtin trait and cannot be implemented",
                       "a type has it if everything that it is made of has it")
        if ty is T.VOID:
            raise fail("void cannot implement a trait")
        owner = ty.module if isinstance(ty, (T.ClassType, T.EnumType)) else trait.module
        if self.current_module not in (trait.module, owner):
            raise fail(f"`{trait}` for `{ty}` must be implemented in the module of the trait or of the type",
                       "otherwise two modules could implement it in different ways")
        if ty in trait.impls:
            raise fail(f"`{ty}` already implements `{trait}`")
        trait.impls.add(ty)
        for m in impl.methods:
            name = m.name.split(".", 1)[1]
            if name not in trait.methods:
                raise CompileError(Diagnostic(
                    self.filename, m.line, m.col, 3, f"trait `{trait}` has no method `{name}`",
                    help=did_you_mean(name, [*trait.methods]),
                ))
            m.name = f"{ty}.{name}"
            self._impl_types[id(m)] = ty
        return trait, ty

    def methods_of(self, ty: T.Type) -> Dict[str, FuncKey]:
        """The methods that `x.m()` can call for an `x` of type `ty`."""
        if isinstance(ty, T.ClassType):
            return {**ty.methods, **self._impl_methods.get(ty, {})}
        if isinstance(ty, T.TypeVar):
            return {n: key for t in ty.bounds for n, key in t.methods.items()}
        return self._impl_methods.get(ty, {})

    def _bind_impl_methods(self, impl: A.ImplDef, ty: T.Type) -> None:
        """Give the type the methods of the impl, and those that the trait has
        a body for."""
        trait = self._resolve_trait(impl.trait)
        methods = (ty.methods if isinstance(ty, T.ClassType) and ty.template is None
                   else self._impl_methods.setdefault(ty, {}))
        given = {m.name: m for m in impl.methods}
        for name, key in trait.methods.items():
            if name in self.methods_of(ty) or isinstance(ty, T.ClassType) and (
                    ty.field_index(name) is not None or name in ty.statics):
                raise CompileError(Diagnostic(
                    self.filename, impl.line, impl.col, 4, f"`{ty}` already has a member `{name}`",
                    help=f"`x.{name}` could mean either; rename one of them",
                ))
            own = f"{ty}.{name}"
            methods[name] = (self.current_module, own) if own in given else (key[0], f"{key[1]} for {ty}")

    def _check_impl(self, impl: A.ImplDef, trait: T.Trait, ty: T.Type) -> None:
        """Compare the methods of an impl with what the trait asks for, and
        make its copies of the others."""
        for name, key in trait.methods.items():
            decl = self.result.functions[key]
            this: Dict[str, T.Type] = {"Self": ty}
            params = [(n, T.substitute(t, this)) for n, t in decl.params]
            ret = T.substitute(decl.return_type, this)
            mkey = self.methods_of(ty)[name]
            sig = self.result.functions.get(mkey)
            if sig is not None:
                if (sig.params, sig.return_type, sig.never) != (params, ret, decl.never):
                    shown = ", ".join(["self", *(f"{n}: {t}" for n, t in params[1:])])
                    raise CompileError(Diagnostic(
                        self.filename, sig.node.line, sig.node.col, 3,
                        f"method `{name}` does not have the signature that `{trait}` asks for",
                        help=f"write `def {name}({shown}) -> {'Never' if decl.never else ret}:`",
                    ))
                continue
            if key not in self._generics:
                raise CompileError(Diagnostic(
                    self.filename, impl.line, impl.col, 4, f"`{ty}` does not implement `{name}` of `{trait}`",
                ))
            node = copy.deepcopy(self._generics[key])
            node.name = mkey[1]
            self.result.functions[mkey] = FuncSig(mkey[1], params, ret, node, key[0], decl.never)
            self.result.instances.append(mkey)
            origin = self._where(impl.line)
            self._pending_instances.append(_Instance(mkey, this, 0, origin))

    def _require_trait(self, ty: T.Type, trait: T.Trait, param: str, func: str, line: int, col: int,
                       length: Optional[int] = None) -> None:
        if T.implements(ty, trait):
            return
        hint: Optional[str]
        if isinstance(ty, T.TypeVar):
            hint = f"declare it as `{ty}: {' + '.join(str(t) for t in (*ty.bounds, trait))}`"
        elif trait in T.BUILTIN_TRAITS.values():
            find = {T.EQ: T.not_comparable, T.SHOW: T.not_printable, T.HASHABLE: T.not_hashable}.get(trait)
            part = find(ty) if find is not None else None
            hint = f"it contains `{part}`" if part is not None and part != ty else None
        else:
            hint = f"add `impl {trait} for {ty}:`"
        raise CompileError(Diagnostic(
            self.filename, line, col, length or len(func),
            f"`{ty}` does not implement `{trait}`, which type parameter `{param}` of `{func}` needs", help=hint,
        ))

    # ---------- generic functions (spec 108) ----------
    def _types_in_scope(self, fn: A.FuncDef) -> Dict[str, T.Type]:
        """The type names that mean something in `fn` only."""
        if id(fn) in self._impl_types:
            return {"Self": self._impl_types[id(fn)]}
        owner = self.trait_map.get(fn.name.split(".", 1)[0])
        if owner is not None and "." in fn.name:
            return {"Self": T.TypeVar("Self", (owner,))}
        return {**self._declare_type_params(fn.type_params)}

    def _require_finite(self, ty: _UserType, node: Union[A.ClassDef, A.EnumDef]) -> None:
        """Reject a generic type that contains itself with ever larger types,
        as in `class N[T]: next: Option[N[List[T]]]` (spec 115)."""
        if not ty.params:
            return
        seen: Set[T.Type] = set()
        todo: List[T.Type] = [ty.apply([*ty.params])]
        while todo:
            t = todo.pop()
            if t in seen:
                continue
            seen.add(t)
            if len(t.name) > _MAX_TYPE_NAME:
                raise CompileError(Diagnostic(
                    self.filename, node.line, node.col, len(node.name),
                    f"`{ty}` contains itself with ever larger types",
                    help="each set of types makes a type of its own, so there must be a finite number of them",
                ))
            todo.extend(T.components(t))

    def _declare_type_params(self, type_params: List[A.TypeParam]) -> Dict[str, T.TypeVar]:
        out: Dict[str, T.TypeVar] = {}
        for p in type_params:
            if (p.name in BUILTIN_TYPES or p.name == "Never" or p.name in self.type_alias_map
                    or p.name in self.class_map or p.name in self.trait_map):
                raise CompileError(Diagnostic(
                    self.filename, p.line, p.col, len(p.name),
                    f"type parameter `{p.name}` has the name of a type",
                    help="give the type parameter another name",
                ))
            bounds = tuple(self._resolve_trait(b) for b in p.bounds)
            seen: Dict[str, T.Trait] = {}
            for trait in bounds:
                for m in trait.methods:
                    if seen.setdefault(m, trait) is not trait:
                        raise CompileError(Diagnostic(
                            self.filename, p.line, p.col, len(p.name),
                            f"both `{seen[m]}` and `{trait}` have a method `{m}`",
                        ))
            out[p.name] = T.TypeVar(p.name, bounds)
        return out

    def _require_inferable(self, fn: A.FuncDef, params: List[Tuple[str, T.Type]], ret: T.Type) -> None:
        used = T.type_vars(ret).union(*(T.type_vars(t) for _, t in params))
        for p in fn.type_params:
            if p.name not in used:
                raise CompileError(Diagnostic(
                    self.filename, p.line, p.col, len(p.name),
                    f"type parameter `{p.name}` is not in the signature of `{fn.name}`",
                    help="a call finds the types from the arguments and the result, so each type "
                         "parameter must be in the type of a parameter or in the return type",
                ))

    def _instantiate(self, key: FuncKey, binding: Dict[str, T.Type], line: int, col: int) -> FuncKey:
        """The key of generic function `key` for the types in `binding`."""
        sig = self.result.functions[key]
        names = [p.name for p in sig.node.type_params]
        for n in names:
            if binding[n] is T.VOID:
                raise CompileError(Diagnostic(
                    self.filename, line, col, len(sig.name),
                    f"type parameter `{n}` of `{sig.name}` cannot be void",
                ))
        for n, var in self._bounds[key].items():
            for trait in var.bounds:
                self._require_trait(binding[n], trait, n, sig.name, line, col)
        if any(T.type_vars(binding[n]) for n in names):
            return key   # in a generic function: known when that is instantiated
        types = {n: binding[n] for n in names}
        name = f"{sig.name}[{', '.join(str(t) for t in types.values())}]"
        ikey: FuncKey = (key[0], name)
        if ikey in self.result.functions:
            return ikey
        depth = self._instance.depth + 1 if self._instance is not None else 0
        if depth > _MAX_INSTANCE_DEPTH or len(name) > _MAX_INSTANCE_NAME:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(sig.name),
                f"`{sig.name}` calls itself with ever larger types",
                help="each set of types is compiled separately, so there must be a finite number of them",
            ))
        node = copy.deepcopy(self._generics[key])
        node.name, node.type_params = name, []
        self.result.functions[ikey] = FuncSig(
            name, [(n, T.substitute(t, types)) for n, t in sig.params],
            T.substitute(sig.return_type, types), node, key[0], sig.never)
        self.result.instances.append(ikey)
        origin = self._where(line)
        self._pending_instances.append(_Instance(ikey, types, depth, origin))
        return ikey

    def _generic_ref(self, expr: A.Expr, locals_: Dict[str, T.Type]) -> Optional[FuncKey]:
        """The generic function that `expr` names, if it does."""
        key: Optional[FuncKey] = None
        if isinstance(expr, A.Name) and expr.name not in locals_ and expr.name not in self.const_map:
            key = (self.current_module, expr.name)
            if key not in self.result.functions:
                key = self._from_env.get(expr.name)
        elif (isinstance(expr, A.FieldAccess) and isinstance(expr.obj, A.Name)
                and expr.obj.name not in locals_ and expr.obj.name in self._import_env):
            key = (self._import_env[expr.obj.name], expr.field)
            self._require_public(*key, expr.line, expr.col, len(expr.field))
        return key if key in self._generics else None

    def _generic_value(self, expr: Union[A.Name, A.FieldAccess], key: FuncKey) -> T.Type:
        """A generic function used as a value: the context says for which types."""
        name = expr.name if isinstance(expr, A.Name) else expr.field
        binding: Dict[str, T.Type] = {}
        want = self._type_hints.get(id(expr))
        ty = self._func_value_type(key)
        if want is not None and not T.match_type(ty, want, binding):
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(name),
                f"`{name}` has type `{ty}`, which does not fit `{want}`",
            ))
        for p in self.result.functions[key].node.type_params:
            if p.name not in binding:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, len(name),
                    f"cannot infer type parameter `{p.name}` of `{name}` used as a value",
                    help="use it where a Callable type is expected: an argument, a variable "
                         "declared with a Callable type, or a return value",
                ))
        key = self._instantiate(key, binding, expr.line, expr.col)
        self.result.func_refs[id(expr)] = key
        return T.substitute(ty, binding)

    def _check_generic_call(self, fn: A.FuncDef, call: A.Call, key: FuncKey, sig: FuncSig,
                            locals_: Dict[str, T.Type]) -> T.Type:
        """A call to a generic function."""
        generic = _Generic([p.name for p in sig.node.type_params], [t for _, t in sig.params], sig.return_type,
                           [p.default for p in sig.node.params])
        binding = self._infer_types(fn, generic, call.args, call.callee, self._type_hints.get(id(call)),
                                    call.line, call.col, locals_)
        self.result.call_resolution[id(call)] = self._instantiate(key, binding, call.line, call.col)
        return T.substitute(sig.return_type, binding)

    def _infer_types(self, fn: A.FuncDef, sig: _Generic, args: List[A.Expr], callee: str,
                     expected: Optional[T.Type], line: int, col: int,
                     locals_: Dict[str, T.Type]) -> Dict[str, T.Type]:
        """Check the arguments of a call that has type parameters, and find
        those: from the arguments, then from the type that the context expects,
        and last from the arguments that do not have a type of their own."""
        binding: Dict[str, T.Type] = {}
        found_in: Dict[str, str] = {}   # type parameter -> what it was found from
        defaults = {id(d) for d in sig.defaults if d is not None}

        def match(pattern: T.Type, actual: T.Type, source: str) -> bool:
            trial = dict(binding)
            if not T.match_type(pattern, actual, trial):
                return False
            for n in trial.keys() - binding.keys():
                found_in[n] = source
            binding.update(trial)
            return True

        def known(t: T.Type) -> bool:
            return T.type_vars(t) <= binding.keys()

        def explain(pattern: T.Type) -> Optional[str]:
            names = [n for n in sig.names if n in binding and n in T.type_vars(pattern)]
            return "; ".join(f"`{n}` is `{binding[n]}`, from {found_in[n]}" for n in names) or None

        def unknown() -> CompileError:
            name = next(n for n in sig.names if n not in binding)
            return CompileError(Diagnostic(
                self.filename, line, col, len(callee),
                f"cannot infer type parameter `{name}` of `{callee}`",
                help=f"nothing in this call says what `{name}` is; declare the type of the argument, "
                     "or of the variable that takes the result",
            ))

        def check(i: int) -> None:
            arg, pattern = args[i], sig.params[i]
            if known(pattern):
                want = T.substitute(pattern, binding)
                at = self._check_expr_expect(fn, arg, locals_, want)
                ok = at == want
            elif self._says_no_type(arg, locals_):
                raise unknown()
            else:
                want = pattern
                at = self._check_open_arg(fn, arg, pattern, binding, locals_)
                ok = match(pattern, at, f"argument {i + 1}")
            if not ok:
                raise CompileError(Diagnostic(
                    self.filename, line, col, len(callee),
                    f"argument {i + 1} of `{callee}`: expected `{want}`, found `{at}`",
                    help=explain(pattern) or conversion_hint(want, at),
                ))

        def wait(i: int) -> int:
            """How long to put off argument i, for others to give the types
            that it cannot be checked without, or says less about."""
            arg, wanted = args[i], sig.params[i]
            if known(wanted):
                return 0
            if self._says_no_type(arg, locals_):
                return 3
            if isinstance(wanted, T.FunctionType) and not all(known(p) for p in wanted.params):
                return 2
            return 1 if isinstance(arg, (A.OkExpr, A.ErrExpr)) else 0

        later: List[int] = []
        for i, arg in enumerate(args):
            if id(arg) in defaults:
                continue
            if (isinstance(arg, A.Lambda) or _is_int_literal(arg) or _needs_context(arg)
                    or self._says_no_type(arg, locals_) or self._generic_ref(arg, locals_) is not None):
                later.append(i)
            else:
                check(i)
        if expected is not None and not known(sig.ret):
            match(sig.ret, expected, "the type expected here")
        while later:
            i = min(later, key=wait)
            later.remove(i)
            check(i)
        if any(n not in binding for n in sig.names):
            raise unknown()
        for i, arg in enumerate(args):
            if id(arg) in defaults:
                assert isinstance(arg, A.ConstValue)
                arg = args[i] = replace(arg, type=T.substitute(arg.type, binding))
                self._check_expr(fn, arg, locals_)
        return binding

    def _infer_user_type(self, fn: A.FuncDef, ty: _UserType, params: List[T.Type], args: List[A.Expr],
                         callee: str, call_id: int, line: int, col: int, locals_: Dict[str, T.Type],
                         defaults: Optional[List[Optional[A.Expr]]] = None) -> T.Type:
        """The type of `Stack(args)` or `Tree.Node(args)` for the generic type
        `ty` (spec 115), after checking the arguments."""
        this = ty.apply([*ty.params])
        binding = self._infer_types(fn, _Generic([p.name for p in ty.params], params, this, defaults or []),
                                    args, callee, self._type_hints.get(call_id), line, col, locals_)
        found = T.substitute(this, binding)
        assert isinstance(found, (T.ClassType, T.EnumType))
        if T.VOID in found.args:
            raise CompileError(Diagnostic(self.filename, line, col, len(callee), "a type argument cannot be void"))
        self._require_bounds(found, line, col, len(callee))
        return found

    def _member(self, ty: T.Type, name: str, line: int, col: int) -> Tuple[FuncKey, FuncSig]:
        """The method `name` of a value of type `ty`. One of a generic class is
        a generic function; this is its instance for the type arguments of `ty`."""
        if not isinstance(ty, T.ClassType) or ty.template is None or name not in ty.template.methods:
            key = self.methods_of(ty)[name]
            return key, self.result.functions[key]
        generic = ty.template.methods[name]
        key = self._instantiate(generic, ty.binding, line, col)
        sig = self.result.functions[generic]
        return key, replace(sig, params=[(n, T.substitute(t, ty.binding)) for n, t in sig.params],
                            return_type=T.substitute(sig.return_type, ty.binding))

    def _open_variant(self, expr: A.Expr, locals_: Dict[str, T.Type]) -> bool:
        """Whether `expr` is a variant without values of a generic enum, such as
        `Tree.Leaf`: like `None`, it takes its type from the context (spec 115)."""
        ty = self._enum_of(expr.obj, locals_) if isinstance(expr, A.FieldAccess) else None
        return ty is not None and bool(ty.params)

    def _takes_type(self, expr: A.Expr, locals_: Dict[str, T.Type]) -> bool:
        """Like _needs_context, also for the variants of generic enums."""
        made: Optional[A.Expr] = None   # `E.V` in `E.V(x)`
        if isinstance(expr, A.Call) and expr.module is not None:
            made = A.FieldAccess(A.Name(expr.module, expr.line, expr.col), expr.callee, expr.line, expr.col)
        elif isinstance(expr, A.CallValue):
            made = expr.callee
        return _needs_context(expr) or self._open_variant(made or expr, locals_)

    def _says_no_type(self, arg: A.Expr, locals_: Dict[str, T.Type]) -> bool:
        """Whether `arg` has a type only where one is expected: `None`, `[]`."""
        if isinstance(arg, A.ListLit):
            return not arg.elems
        if isinstance(arg, A.DictLit):
            return not arg.keys
        return isinstance(arg, A.NoneExpr) or self._open_variant(arg, locals_) or any(self._is_builtin_call(arg, name, locals_)
                   for name in ("list_new", "dict_new", "chan_new", "ptr_null"))

    def _check_open_arg(self, fn: A.FuncDef, arg: A.Expr, pattern: T.Type, binding: Dict[str, T.Type],
                        locals_: Dict[str, T.Type]) -> T.Type:
        """Check an argument whose parameter type has unknown type parameters."""
        if not isinstance(pattern, T.FunctionType):
            return self._check_expr(fn, arg, locals_)
        params = [T.substitute(p, binding) for p in pattern.params]
        if isinstance(arg, A.Lambda) and len(arg.params) != len(params):
            self._type_hints[id(arg)] = T.FunctionType(params, pattern.ret)   # for the error message
        elif isinstance(arg, A.Lambda):
            for name, pt in zip(arg.params, params, strict=True):
                unknown = T.type_vars(pt) - self._type_vars.keys()
                if unknown:
                    raise CompileError(Diagnostic(
                        self.filename, arg.line, arg.col, 6,
                        f"cannot infer the type of `{name}` in this lambda: "
                        f"nothing says what `{min(unknown)}` is",
                        help="declare the type of the other arguments, or pass a function instead of a lambda",
                    ))
            # Nothing states what the lambda returns, so look at its body first.
            ret = self._check_expr(fn, arg.body, {**locals_, **dict(zip(arg.params, params, strict=True))})
            self._type_hints[id(arg)] = T.FunctionType(params, ret)
        ref = self._generic_ref(arg, locals_)
        if ref is not None:
            # The parameters may be enough to know what the function returns.
            ty = self._func_value_type(ref)
            inner: Dict[str, T.Type] = {}
            fits = len(ty.params) == len(params) and all(
                [T.match_type(p, a, inner) for p, a in zip(ty.params, params, strict=True)])
            # If it does not fit, the hint is there for the error message.
            self._type_hints[id(arg)] = T.substitute(ty, inner) if fits else T.FunctionType(params, pattern.ret)
        return self._check_expr(fn, arg, locals_)

    def _register_const(self, cdef: A.ConstDef, mod: A.Module) -> None:
        taken = (
            cdef.name in self.const_map or cdef.name in self.class_map
            or cdef.name in self.type_alias_map or cdef.name in BUILTIN_FUNCS
            or any(fn.name == cdef.name for fn in mod.functions)
        )
        if taken:
            raise CompileError(Diagnostic(
                self.filename, cdef.line, cdef.col, len(cdef.name),
                f"`{cdef.name}` is already defined", labels=self._first_defined(mod, cdef),
            ))
        declared = self._resolve_type(cdef.type_expr)
        self._const_home[id(cdef)] = (self.current_module, declared)
        self.const_map[cdef.name] = (cdef, declared)

    def _const_value(self, cdef: A.ConstDef) -> object:
        """The value of a constant, computed when first needed: constants may
        refer to each other in any order (spec 97)."""
        if isinstance(cdef.value, A.ConstValue):
            return cdef.value.value
        if id(cdef) not in self._const_home:
            return cdef.value.value   # type: ignore[union-attr]  # an enum variant: its index
        if id(cdef) in self._const_failed:
            # Already reported; a message with ERROR_NAME is not shown.
            raise CompileError(Diagnostic(self.filename, cdef.line, cdef.col, 1, T.ERROR_NAME))
        came_from = self.current_module
        home, declared = self._const_home[id(cdef)]
        self._enter_module(home)
        try:
            if id(cdef) in self._const_active:
                raise CompileError(Diagnostic(
                    self.filename, cdef.line, cdef.col, len(cdef.name),
                    f"the value of constant `{cdef.name}` depends on itself",
                ))
            self._const_active.add(id(cdef))
            cdef.value = self._fold_constant(cdef.value, declared, lambda ty: CompileError(Diagnostic(
                self.filename, cdef.line, cdef.col, len(cdef.name),
                f"type mismatch: declared `{declared}`, value has type `{ty}`",
                help=conversion_hint(declared, ty),
            )))
            return cdef.value.value
        except CompileError:
            self._const_failed.add(id(cdef))
            raise
        finally:
            self._const_active.discard(id(cdef))
            self._enter_module(came_from)

    def _fold_constant(self, expr: A.Expr, declared: T.Type,
                       mismatch: Callable[[T.Type], CompileError]) -> A.ConstValue:
        """Check the constant expression `expr` against its declared type and
        compute it (spec 97)."""
        self._require_constant(expr)
        nowhere = A.FuncDef("", [], A.TypeName("void", expr.line, expr.col), [], expr.line, expr.col)
        ty = self._check_expr_expect(nowhere, expr, {}, declared)
        if ty != declared:
            raise mismatch(ty)

        def ref(e: A.Expr) -> object:
            variant = self.result.variant_refs.get(id(e))
            if variant is not None:
                return variant[1] if isinstance(e, (A.Call, A.CallValue)) else (variant[1], ())
            return self._const_value(self.result.const_refs[id(e)])

        try:
            value = evaluate(expr, lambda e: self.result.expr_types[id(e)], ref)
        except ConstError as err:
            raise CompileError(Diagnostic(self.filename, err.node.line, err.node.col, 1, err.message)) from None
        return A.ConstValue(value, declared, expr, expr.line, expr.col)

    def _check_list_comp(self, fn: A.FuncDef, expr: A.ListComp, locals_: Dict[str, T.Type]) -> T.Type:
        """`[elem for names in iterable if cond]` (spec 102). Its variables hide
        those of the function, and names a closure would capture."""
        targets = self._loop_targets(fn, expr.loop, locals_)
        inner = {**locals_, **targets}
        candidates = self._closure_stack[-1].candidates if self._closure_stack else set()
        hidden = candidates & targets.keys()
        candidates -= hidden
        try:
            if expr.cond is not None:
                ct = self._check_expr(fn, expr.cond, inner)
                if ct is not T.BOOL:
                    raise CompileError(Diagnostic(
                        self.filename, expr.cond.line, expr.cond.col, 1,
                        f"comprehension condition must be bool, found `{ct}`",
                    ))
            hint = self._type_hints.get(id(expr))
            elem = (self._check_expr_expect(fn, expr.elem, inner, hint.elem) if isinstance(hint, T.ListType)
                    else self._check_expr(fn, expr.elem, inner))
        finally:
            candidates |= hidden
        if elem is T.VOID:
            raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                          "list elements cannot be void"))
        return T.list_of(elem)

    def _loop_targets(self, fn: A.FuncDef, stmt: A.ForEach, locals_: Dict[str, T.Type]) -> Dict[str, T.Type]:
        """Check the iterable of a loop; the types of the loop variables."""
        if isinstance(stmt.iterable, A.RangeExpr):
            rng = stmt.iterable
            for part in (rng.start, rng.stop, rng.step):
                pt = self._check_expr_expect(fn, part, locals_, T.INT)
                if pt is not T.INT:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 3,
                        f"range() takes int, found `{pt}`",
                        help=conversion_hint(T.INT, pt),
                    ))
            self.result.foreach_types[id(stmt)] = T.INT
            return {stmt.names[0]: T.INT}
        it_ty = self._check_expr(fn, stmt.iterable, locals_)
        if isinstance(it_ty, T.ListType):
            elem: T.Type = it_ty.elem
        elif isinstance(it_ty, T.DictType):
            elem = it_ty.key  # iterates over the keys, in insertion order
        elif isinstance(it_ty, T.ChannelType):
            elem = it_ty.elem  # receives until the channel is closed
        elif it_ty is T.STRING:
            elem = T.STRING
        elif it_ty is T.BYTES:
            elem = T.U8
        elif isinstance(it_ty, T.ClassType):
            elem = self._next_type(it_ty, stmt)
        else:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, 3,
                f"cannot iterate over `{it_ty}`",
            ))
        targets = {stmt.names[0]: elem}
        if len(stmt.names) > 1:
            if not isinstance(elem, T.TupleType) or len(elem.elems) != len(stmt.names):
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 3,
                    f"cannot unpack `{elem}` into {len(stmt.names)} names",
                    help="use `dict_items(d)` for the keys and values of a dict"
                         if isinstance(it_ty, T.DictType) and len(stmt.names) == 2 else None,
                ))
            targets = {}
            for name, et in zip(stmt.names, elem.elems, strict=True):
                if name in targets:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 3,
                        f"`{name}` appears more than once in unpacking",
                    ))
                if name != "_":
                    targets[name] = et
        self.result.foreach_types[id(stmt)] = elem
        return targets

    def _next_type(self, cls: T.ClassType, stmt: A.ForEach) -> T.Type:
        """What `for x in r` gives for a record with `next(self) -> Option[T]`:
        T (spec 99)."""
        sig = self._member(cls, "next", stmt.line, stmt.col)[1] if "next" in cls.methods else None
        if sig is None or len(sig.params) != 1 or not isinstance(sig.return_type, T.OptionType):
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, 3,
                f"cannot iterate over `{cls}`",
                help="a record can be iterated over when it has a method `next(self) -> Option[T]`",
            ))
        return sig.return_type.inner

    def _fold_default(self, expr: A.Expr, ty: T.Type, name: str, line: int, col: int) -> A.ConstValue:
        return self._fold_constant(expr, ty, lambda dt: CompileError(Diagnostic(
            self.filename, line, col, len(name), f"default value of `{name}` must be {ty}, found `{dt}`",
        )))

    def _require_constant(self, expr: A.Expr) -> None:
        """Reject an expression that only a running program can compute."""
        parts: List[A.Expr] = []
        ok = True
        if isinstance(expr, A.Name):
            ok = expr.name in self.const_map
        elif isinstance(expr, A.FieldAccess):
            ok = self._enum_of(expr.obj, {}) is not None or (
                isinstance(expr.obj, A.Name) and expr.field in self._consts_by_module.get(
                    self._import_env.get(expr.obj.name, ""), {}))
        elif isinstance(expr, A.Call):
            # `Enum.Variant(...)`
            ok = expr.module is not None and isinstance(self.class_map.get(expr.module), T.EnumType)
            parts = expr.args
        elif isinstance(expr, A.CallValue):
            ok = isinstance(expr.callee, A.FieldAccess) and self._enum_of(expr.callee.obj, {}) is not None
            parts = expr.args
        elif isinstance(expr, A.UnaryOp):
            parts = [expr.operand]
        elif isinstance(expr, A.BinOp):
            parts = [expr.left, expr.right]
        elif isinstance(expr, A.IfExpr):
            parts = [expr.cond, expr.then, expr.els]
        elif isinstance(expr, (A.ListLit, A.TupleLit)):
            parts = expr.elems
        elif isinstance(expr, (A.SomeExpr, A.OkExpr, A.ErrExpr)):
            parts = [expr.arg]
        else:
            ok = isinstance(expr, (A.IntLit, A.FloatLit, A.BoolLit, A.StringLit, A.BytesLit, A.NoneExpr,
                                   A.ConstValue))
        if not ok:
            what = f"`{expr.name}` is not a constant" if isinstance(expr, A.Name) else "this is not a constant expression"
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(expr.name) if isinstance(expr, A.Name) else 1, what,
                help="constants and default values are made of literals, other constants, enum variants, "
                     "operators, lists, tuples, and Some / None / Ok / Err",
            ))
        for p in parts:
            self._require_constant(p)

    def _bind_imported_consts(self, mod: A.Module) -> None:
        """`from x import NAME` where NAME is a constant of x (spec 35)."""
        for imp in mod.imports:
            if imp.names is None:
                continue
            src = self._consts_by_module.get(imp.module, {})
            for src_name, alias in imp.names:
                if src_name in src:
                    local = alias or src_name
                    if local in self.const_map or local in self.class_map or local in self.type_alias_map:
                        raise CompileError(Diagnostic(
                            self.filename, imp.line, imp.col, max(1, len(local)),
                            f"imported name `{local}` collides with a local definition",
                        ))
                    self.const_map[local] = src[src_name]

    def _qualified_type(self, qualifier: str, name: str, line: int, col: int) -> T.Type:
        """Resolve `qualifier.Name` to a class, enum, or alias of an imported module."""
        if qualifier not in self._import_env:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(qualifier),
                f"module '{qualifier}' is not imported here",
            ))
        real = self._import_env[qualifier]
        self._require_public(real, name, line, col, len(qualifier) + 1 + len(name))
        classes, aliases = self._classes_by_module.get(real, {}), self._aliases_by_module.get(real, {})
        found = classes.get(name) or aliases.get(name)
        if found is None:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(qualifier) + 1 + len(name),
                f"module '{qualifier}' has no type `{name}`",
                help=did_you_mean(name, self._visible(real, [*classes, *aliases])),
            ))
        return found

    def _bind_imported_aliases(self, mod: A.Module) -> None:
        """`from x import H [as J]` where H is a type alias of x (spec 100)."""
        local_funcs = {fn.name for fn in mod.functions}
        for imp in mod.imports:
            if imp.names is None:
                continue
            src = self._aliases_by_module[imp.module]
            for src_name, alias in imp.names:
                if src_name not in src:
                    continue
                local = alias or src_name
                if local in self.class_map or local in self.type_alias_map or local in local_funcs:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"imported name `{local}` collides with a local function or type",
                    ))
                self.type_alias_map[local] = src[src_name]

    def _bind_imported_classes(self, mod: A.Module) -> None:
        """`from x import C [as D]` where C is a class of x: make it visible in
        the current module's class table under its local name (spec 20)."""
        local_funcs = {fn.name for fn in mod.functions}
        for imp in mod.imports:
            if imp.names is None:
                continue
            src_classes = self._classes_by_module.get(imp.module, {})
            for src_name, alias in imp.names:
                if src_name not in src_classes:
                    continue  # a function import; handled by _build_from_env
                local = alias or src_name
                if local in self.class_map or local in local_funcs:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"imported name `{local}` collides with a local function or class",
                    ))
                self.class_map[local] = src_classes[src_name]

    # ---------- visibility (spec 117) ----------
    def _require_public_imports(self, mod: A.Module) -> None:
        for imp in mod.imports:
            for name, _ in imp.names or []:
                self._require_public(imp.module, name, imp.line, imp.col, 4)

    def _require_public(self, module: str, name: str, line: int, col: int, length: int) -> None:
        """Reject the use of a name that the imported `module` keeps to itself.
        A name that it does not have is left to the caller."""
        mod = self.program.modules[module]
        if not mod.sealed or name in mod.public:
            return
        found = next((d for d in _definitions(mod) if d.name == name), None)
        if found is not None:
            message, hint = f"`{name}` of module '{module}' is not `pub`", "add `pub` before the definition"
            labels = [self._label(module, found, 1, "defined here")]
        elif any(name == (alias or n) for imp in mod.imports for n, alias in imp.names or []):
            message, hint = f"`{name}` is an import of module '{module}'", "import it from the module that defines it"
            labels = []
        else:
            return
        raise CompileError(Diagnostic(self.filename, line, col, length, message, help=hint, labels=labels))

    def _visible(self, module: str, names: Iterable[str]) -> List[str]:
        mod = self.program.modules[module]
        return [n for n in names if not mod.sealed or n in mod.public]

    def _where(self, line: int) -> str:
        file, at = self.program.locate(self.filename, line)
        return f"{Path(file).name}:{at}"

    def _build_import_env(self, mod: A.Module) -> Dict[str, str]:
        """Resolve module qualifiers for one module: visible name -> real
        module. Only plain/aliased imports (names is None) contribute; from
        imports bind individual names instead. Detects duplicate qualifiers."""
        env: Dict[str, str] = {}
        for imp in mod.imports:
            if imp.names is not None:
                continue  # `from x import ...` does not introduce a qualifier
            visible = imp.alias or imp.name
            if visible in env:
                raise CompileError(Diagnostic(
                    self.filename, imp.line, imp.col, max(1, len(visible)),
                    f"duplicate import qualifier `{visible}`",
                ))
            env[visible] = imp.module
        return env

    def _build_from_env(self, mod_name: Optional[str], mod: A.Module) -> Dict[str, FuncKey]:
        """Resolve `from x import y [as w]` bindings for one module: local name
        -> (source_module, source_name). Detects collisions with local
        functions, builtins, and other from-bindings."""
        env: Dict[str, FuncKey] = {}
        local_names = {fn.name for fn in mod.functions} | {c.name for c in mod.classes}
        for imp in mod.imports:
            if imp.names is None:
                continue  # plain `import x` / `import x as m`
            for src_name, alias in imp.names:
                local = alias or src_name
                if src_name in self._classes_by_module.get(imp.module, {}):
                    continue  # a class import; bound by _bind_imported_classes
                if src_name in self._consts_by_module.get(imp.module, {}):
                    continue  # a constant import; bound by _bind_imported_consts
                if src_name in self._aliases_by_module.get(imp.module, {}):
                    continue  # an alias import; bound by _bind_imported_aliases
                if src_name in self._traits_by_module.get(imp.module, {}):
                    continue  # a trait import; bound by _bind_imported_traits
                src_key: FuncKey = (imp.module, src_name)
                if src_key not in self.result.functions:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(src_name)),
                        f"module '{imp.module}' has no function, type, or constant `{src_name}`",
                        help=did_you_mean(src_name, self._visible(imp.module, [
                            *self._module_funcs(imp.module), *self._classes_by_module.get(imp.module, {}),
                            *self._aliases_by_module.get(imp.module, {}),
                            *self._consts_by_module.get(imp.module, {})])),
                    ))
                if local in BUILTIN_FUNCS and local not in _SHADOWABLE:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"imported name `{local}` collides with a builtin",
                    ))
                if local in local_names or local in self.type_alias_map:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"imported name `{local}` collides with a local function or class",
                    ))
                if local in env:
                    raise CompileError(Diagnostic(
                        self.filename, imp.line, imp.col, max(1, len(local)),
                        f"duplicate imported name `{local}`",
                    ))
                env[local] = src_key
        return env

    # ---------- function body ----------
    def _reject_nested_defer(self, stmts: List[A.Stmt], top: bool) -> None:
        """`defer` is only allowed directly in a function body (spec 47)."""
        for s in stmts:
            if isinstance(s, A.Defer) and not top:
                raise CompileError(Diagnostic(self.filename, s.line, s.col, 5,
                                              "defer is only allowed at the top level of a function"))
            value = getattr(s, "value", None)
            if isinstance(value, A.MatchExpr):
                self._reject_nested_defer([value.match], False)
            for attr in ("then_body", "else_body", "body", "some_block", "none_block",
                         "ok_block", "err_block", "update"):
                inner = getattr(s, attr, None)
                if isinstance(inner, list):
                    self._reject_nested_defer(inner, False)
            if isinstance(s, (A.ValueMatch, A.SelectStmt)):
                for arm in s.arms:
                    self._reject_nested_defer(arm.body, False)

    # ---------- closures (spec 71) ----------
    def _note_use(self, name: str) -> None:
        """A read of local `name`: inside a closure, a name from the
        enclosing function becomes a capture."""
        for fr in self._frames:
            fr.used.add(name)
        if self._closure_stack and name in self._closure_stack[-1].candidates:
            self._closure_stack[-1].used.add(name)

    # ---------- warnings (spec 73) ----------
    def _in_stdlib(self) -> bool:
        """The stdlib's warnings are not the user's to fix."""
        return Path(self.filename).resolve().parent == stdlib_dir().resolve()

    def _note_decl(self, name: str, line: int, col: int) -> None:
        """A local declared by `x: T = e`, `x = e`, or tuple unpacking."""
        if self._frames and not name.startswith("_"):
            self._frames[-1].decls.append((name, line, col))

    def _pop_frame(self) -> None:
        fr = self._frames.pop()
        if self._in_stdlib():
            return
        for name, line, col in fr.decls:
            if name not in fr.used:
                self.result.warnings.append(Diagnostic(
                    self.filename, line, col, len(name),
                    f"unused variable `{name}`", severity="warning",
                    help=f"remove it, or name it `_{name}` if it is unused on purpose",
                    code="unused-variable",
                ))

    def _reject_captured_assign(self, stmt: A.Stmt) -> None:
        if not self._closure_stack:
            return
        names: List[str] = []
        if isinstance(stmt, (A.VarDecl, A.Assign)):
            names = [stmt.name]
        elif isinstance(stmt, A.TupleAssign):
            names = list(stmt.names)
        elif isinstance(stmt, A.ForEach):
            names = list(stmt.names)
        for n in names:
            if n in self._closure_stack[-1].candidates:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, max(1, len(n)),
                    f"`{n}` belongs to the enclosing function: a closure captures it by value "
                    f"and cannot assign to it (spec 71)",
                    help="keep shared mutable state in a record field, or use a different name",
                ))

    def _check_future_control(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """cancel(f), cancelled(), is_done(f), await_timeout(f, ms) (spec 82)."""
        arity = {"cancel": 1, "cancelled": 0, "is_done": 1, "await_timeout": 2}[call.callee]
        if len(call.args) != arity:
            noun = "argument" if arity == 1 else "arguments"
            raise CompileError(Diagnostic(self.filename, call.line, call.col, len(call.callee),
                                          f"{call.callee} takes {arity} {noun}, got {len(call.args)}"))
        if call.callee == "cancelled":
            return T.BOOL
        ft = self._check_expr(fn, call.args[0], locals_)
        if not isinstance(ft, T.FutureType):
            raise CompileError(Diagnostic(self.filename, call.line, call.col, len(call.callee),
                                          f"{call.callee} argument must be a Future, found `{ft}`"))
        if call.callee == "cancel":
            return T.VOID
        if call.callee == "is_done":
            return T.BOOL
        if ft.inner is T.VOID:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                "await_timeout needs a Future with a value, found `Future[void]`",
                help="wait with `is_done(f)` and `sleep`, then `await f`",
            ))
        mt = self._check_expr_expect(fn, call.args[1], locals_, T.INT)
        if mt is not T.INT:
            raise CompileError(Diagnostic(self.filename, call.line, call.col, len(call.callee),
                                          f"await_timeout timeout must be int milliseconds, found `{mt}`"))
        return T.option_of(ft.inner)

    def _check_operands(self, fn: A.FuncDef, left: A.Expr, right: A.Expr,
                        locals_: Dict[str, T.Type]) -> Tuple[T.Type, T.Type]:
        """The types of two operands that should agree. A literal takes the
        integer type of the other one: `x + 1`, `1 << n`, `b == 255` (spec 80)."""
        if _is_int_literal(right) and not _is_int_literal(left):
            lt = self._check_expr(fn, left, locals_)
            return lt, self._check_expr_expect(fn, right, locals_, lt)
        if _is_int_literal(left) and not _is_int_literal(right):
            rt = self._check_expr(fn, right, locals_)
            return self._check_expr_expect(fn, left, locals_, rt), rt
        lt = self._check_expr(fn, left, locals_)
        return lt, self._check_expr(fn, right, locals_)

    def _check_eq_operands(self, fn: A.FuncDef, left: A.Expr, right: A.Expr,
                           locals_: Dict[str, T.Type]) -> Tuple[T.Type, T.Type]:
        """The operands of `==` / `!=`: `[]`, `None`, `Ok(x)`, ... take the
        type of the other side (spec 88)."""
        if self._takes_type(right, locals_):
            lt = self._check_expr(fn, left, locals_)
            return lt, self._check_expr_expect(fn, right, locals_, lt)
        if self._takes_type(left, locals_):
            rt = self._check_expr(fn, right, locals_)
            return self._check_expr_expect(fn, left, locals_, rt), rt
        return self._check_operands(fn, left, right, locals_)

    def _check_in(self, fn: A.FuncDef, expr: A.BinOp, locals_: Dict[str, T.Type]) -> T.Type:
        """`x in c` and `x not in c` (spec 89): an element of a List, a key of
        a Dict, or a substring."""
        def fail(message: str, hint: Optional[str] = None) -> CompileError:
            return CompileError(Diagnostic(self.filename, expr.line, expr.col, len(expr.op), message, help=hint))

        if isinstance(expr.right, A.ListLit) and not _is_int_literal(expr.left) and not self._takes_type(expr.left, locals_):
            # `x in [1, 2]`: the literal's elements take the type of x.
            lt = self._check_expr(fn, expr.left, locals_)
            ct = self._check_expr_expect(fn, expr.right, locals_, T.list_of(lt))
        else:
            ct = self._check_expr(fn, expr.right, locals_)
            want = _member_type(ct)
            lt = (self._check_expr(fn, expr.left, locals_) if want is None
                  else self._check_expr_expect(fn, expr.left, locals_, want))
        want = _member_type(ct)
        if want is None:
            raise fail(f"`{expr.op}` needs a List, a Dict, a string or Bytes on the right, found `{ct}`")
        if lt != want:
            raise fail(f"`{expr.op}` on `{ct}` needs `{want}` on the left, found `{lt}`",
                       conversion_hint(want, lt))
        bad = T.not_comparable(want)
        if bad is not None:
            raise fail(f"`{expr.op}` cannot compare `{want}`" + _because(want, bad))
        return T.BOOL

    def _require_printable(self, ty: T.Type, problem: str, call: A.Call) -> None:
        bad = T.not_printable(ty)
        if bad is not None:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                f"{problem} `{ty}`" + _because(ty, bad),
            ))

    def _check_overflow_arith(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """checked_add(a, b) -> Option[T], saturating_add(a, b) -> T, and the
        same for sub and mul, for every integer type T (spec 83)."""
        def fail(message: str, hint: Optional[str] = None) -> CompileError:
            return CompileError(Diagnostic(self.filename, call.line, call.col, len(call.callee),
                                           message, help=hint))
        if len(call.args) != 2:
            raise fail(f"{call.callee} takes 2 arguments, got {len(call.args)}")
        lt, rt = self._check_operands(fn, call.args[0], call.args[1], locals_)
        if not T.is_integer(lt) or lt != rt:
            raise fail(f"{call.callee} requires the same integer type for both arguments, "
                       f"found `{lt}` and `{rt}`",
                       conversion_hint(lt, rt) if T.is_integer(lt) else None)
        return T.option_of(lt) if call.callee in _CHECKED_ARITH else lt

    def _check_int_literal(self, lit: A.IntLit, ty: T.IntType, negated: bool) -> None:
        v = -lit.value if negated else lit.value
        if not ty.min <= v <= ty.max:
            raise CompileError(Diagnostic(
                self.filename, lit.line, lit.col, len(str(lit.value)),
                f"integer literal `{v}` is out of range for `{ty}` ({ty.min}..{ty.max})",
            ))

    def _check_try(self, fn: A.FuncDef, expr: A.TryExpr, locals_: Dict[str, T.Type]) -> T.Type:
        """`x?` (spec 79): the payload of `Some` / `Ok`; `None` / `Err(e)`
        returns from the enclosing function, which must return an Option, or
        a Result with the same error type."""
        tgt = self._check_expr(fn, expr.target, locals_)
        if self._in_defer:
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, 1,
                "`?` cannot be used in a deferred statement: it runs while the function returns",
            ))
        sig = self.result.functions.get((self.current_module, fn.name))
        ret = sig.return_type if sig is not None else None
        if isinstance(tgt, T.OptionType):
            if not isinstance(ret, T.OptionType):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 1,
                    f"`?` on `{tgt}` needs the function to return an Option, "
                    f"but it returns `{ret if ret is not None else 'nothing'}`",
                    help="use `match` to handle `None` here",
                ))
            return tgt.inner
        if isinstance(tgt, T.ResultType):
            if not (isinstance(ret, T.ResultType) and ret.err == tgt.err):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 1,
                    f"`?` on `{tgt}` needs the function to return `Result[_, {tgt.err}]`, "
                    f"but it returns `{ret if ret is not None else 'nothing'}`",
                    help="use `match` to handle or convert the `Err` here",
                ))
            return tgt.ok
        raise CompileError(Diagnostic(
            self.filename, expr.line, expr.col, 1,
            f"`?` requires an Option or a Result, found `{tgt}`",
        ))

    def _check_closure(self, fn: A.FuncDef, node: object, label: str,
                       params: List[Tuple[str, T.Type]], ret: T.Type, body: List[A.Stmt],
                       outer: Dict[str, T.Type], self_name: Optional[str],
                       line: int, col: int) -> ClosureInfo:
        """Check the body of a nested def / lambda as a function of its own.
        Every local of the enclosing function visible here may be read; the
        ones that are become captures, copied when the closure is created."""
        self._closure_counter += 1
        qual = f"{fn.name}${label}${self._closure_counter}"
        key: FuncKey = (self.current_module, qual)
        synth = A.FuncDef(qual, [A.Param(n, A.TypeName("int", line, col), line, col) for n, _ in params],
                          A.TypeName("void", line, col), body, line, col)
        self.result.functions[key] = FuncSig(qual, params, ret, synth, self.current_module)
        ftype = T.FunctionType([t for _, t in params], ret)
        candidates = dict(outer)
        inner: Dict[str, T.Type] = dict(outer)
        if self_name is not None:
            candidates.pop(self_name, None)
            inner[self_name] = ftype   # the closure can call itself
        for pn, pt in params:
            candidates.pop(pn, None)
            inner[pn] = pt
            self.result.local_types[(self.current_module, qual, pn)] = pt
        ctx = _ClosureCtx(set(candidates), set())
        self._closure_stack.append(ctx)
        self._frames.append(_Frame())
        saved_loops, saved_defer, saved_values = self._loops, self._in_defer, self._match_values
        self._match_values = []
        self._loops = []   # break / continue do not cross into a closure
        self._in_defer = 0
        try:
            self._reject_nested_defer(body, True)
            ended = self._check_block(synth, body, inner, ret)
        finally:
            self._closure_stack.pop()
            self._loops, self._in_defer, self._match_values = saved_loops, saved_defer, saved_values
        self._pop_frame()
        if ret is not T.VOID and not ended:
            raise CompileError(Diagnostic(self.filename, line, col, max(1, len(label)),
                                          f"function `{label}` does not return on all paths"))
        captures = sorted((n, candidates[n]) for n in ctx.used)
        # A capture of the enclosing closure's own capture is a use there too.
        if self._closure_stack:
            for n, _ in captures:
                self._note_use(n)
        info = ClosureInfo(key, synth, captures, self_name, ftype)
        self.result.closures[id(node)] = info
        return info

    def _check_extern_types(self, fn: A.FuncDef, params: List[Tuple[str, T.Type]], rt: T.Type) -> None:
        """Only integers, float, bool, and ptr[T] cross the C boundary (spec 81)."""
        def bad(t: T.Type, what: str, line: int, col: int, length: int) -> CompileError:
            hint = None
            if t is T.STRING:
                hint = "pass a NUL-terminated copy with `cstr(s)` as a `ptr[u8]`"
            elif t is T.BYTES:
                hint = "pass the bytes with `bytes_ptr(b)` as a `ptr[u8]` and the length separately"
            return CompileError(Diagnostic(
                self.filename, line, col, length,
                f"{what} of extern function `{fn.name}` cannot be `{t}`: "
                "only integers, float, bool, and ptr[T] can be passed to C",
                help=hint,
            ))
        for (pname, pt), prm in zip(params, fn.params, strict=True):
            if not _ffi_type(pt):
                raise bad(pt, f"parameter `{pname}`", prm.line, prm.col, len(pname))
        if rt is not T.VOID and not _ffi_type(rt):
            raise bad(rt, "the return type", fn.line, fn.col, len(fn.name))
        hook = FREESTANDING_HOOKS.get(fn.extern_symbol or "")
        if hook is not None and ([t for _, t in params], rt) != hook:
            raise CompileError(Diagnostic(
                self.filename, fn.line, fn.col, len(fn.name),
                f"`{fn.extern_symbol}` must have the type `({', '.join(map(str, hook[0]))}) -> {hook[1]}`",
            ))
        others = [(k, s) for k, s in self.result.functions.items()
                  if s.node.extern_symbol == fn.extern_symbol]
        for _, other in others:
            if fn.exported and other.node.exported:
                raise CompileError(Diagnostic(
                    self.filename, fn.line, fn.col, len(fn.name),
                    f"C symbol `{fn.extern_symbol}` is already defined by `{other.name}`",
                ))
            if ([t for _, t in other.params], other.return_type) != ([t for _, t in params], rt):
                raise CompileError(Diagnostic(
                    self.filename, fn.line, fn.col, len(fn.name),
                    f"C symbol `{fn.extern_symbol}` is already declared with a different signature",
                ))

    def _is_cell(self, fn: A.FuncDef) -> bool:
        return self._cell is not None and self.current_module is None and fn.name == self._cell.name

    def _declares_again(self, stmt: A.VarDecl, locals_: Dict[str, T.Type]) -> bool:
        """Whether `stmt` declares a variable that an earlier cell declared,
        which is allowed once in a cell."""
        cell = self._cell
        if cell is None or locals_ is not cell.after or stmt.name in cell.redeclared or stmt.name not in cell.before:
            return False
        cell.redeclared.add(stmt.name)
        return True

    def _check_func(self, fn: A.FuncDef) -> None:
        if fn.declared_only or fn.asm is not None:
            return
        self._closure_counter = 0   # so that their names do not depend on other functions
        self._reject_nested_defer(fn.body, True)
        sig = self.result.functions[(self.current_module, fn.name)]
        # Local scope: param name -> Type. New scopes are pushed for if/while bodies,
        # but in rw the entire function shares one flat scope. Re-declaring an
        # existing local is an error.
        locals_: Dict[str, T.Type] = {}
        for pname, pty in sig.params:
            locals_[pname] = pty
            self.result.local_types[(self.current_module, fn.name, pname)] = pty
        if self._is_cell(fn):
            assert self._cell is not None
            self._cell.before = self._cell.enter(self)
            locals_ = self._cell.after
            locals_.update(self._cell.before)
        self._frames.append(_Frame())
        ended = self._check_block(fn, fn.body, locals_, T.NEVER if sig.never else sig.return_type)
        self._pop_frame()
        if sig.never and not ended:
            raise CompileError(Diagnostic(
                self.filename, fn.line, fn.col, len(fn.name),
                f"function `{fn.name}` is declared `-> Never` but can reach its end",
            ))
        if sig.return_type is not T.VOID and not ended:
            raise CompileError(Diagnostic(
                self.filename, fn.line, fn.col, len(fn.name),
                f"function `{fn.name}` does not return on all paths",
            ))

    def _check_block(
        self,
        fn: A.FuncDef,
        stmts: List[A.Stmt],
        locals_: Dict[str, T.Type],
        ret_ty: T.Type,
    ) -> bool:
        """Returns True if this block definitely returns on every path."""
        block_returns = False
        for stmt in stmts:
            try:
                stmt_returns = self._check_stmt(fn, stmt, locals_, ret_ty)
            except CompileError as e:
                if not self._mentions_error(stmt, locals_):
                    self._record(e)
                self._recover_from(fn, stmt, locals_, ret_ty)
                stmt_returns = True   # unknown: do not report a missing return as well
            block_returns = block_returns or stmt_returns
        return block_returns

    @staticmethod
    def _mentions_error(stmt: A.Stmt, locals_: Dict[str, T.Type]) -> bool:
        """Whether `stmt`, not counting nested blocks, uses a variable whose
        declaration did not compile. An error in it is then most likely a
        consequence of that one."""
        broken = {n for n, t in locals_.items() if T.ERROR_NAME in str(t)}

        def uses(node: object) -> bool:
            if isinstance(node, A.StringLit):
                return False
            if isinstance(node, str):
                return node in broken
            if isinstance(node, (list, tuple)):
                return any(uses(x) for x in node if not isinstance(x, get_args(A.Stmt)))
            return is_dataclass(node) and any(uses(getattr(node, f.name)) for f in fields(node))

        return bool(broken) and uses(stmt)

    def _recover_from(self, fn: A.FuncDef, stmt: A.Stmt, locals_: Dict[str, T.Type], ret_ty: T.Type) -> None:
        """After an error in `stmt`: declare the names it would have declared
        and, if the error is in the header of a compound statement, check its
        blocks (spec 84)."""
        if isinstance(stmt, A.VarDecl):
            if stmt.name not in locals_:
                locals_[stmt.name] = T.ERROR
                try:
                    declared = self._resolve_type(stmt.type_expr)
                except CompileError:
                    return
                if declared is not T.VOID:
                    locals_[stmt.name] = declared
        elif isinstance(stmt, A.Assign):
            if stmt.name not in self.const_map:
                locals_.setdefault(stmt.name, T.ERROR)
        elif isinstance(stmt, A.TupleAssign):
            for name in stmt.names:
                if name != "_" and name not in self.const_map:
                    locals_.setdefault(name, T.ERROR)
        elif isinstance(stmt, A.LocalFunc):
            locals_.setdefault(stmt.func.name, T.ERROR)
        elif isinstance(stmt, A.If):
            self._check_block(fn, stmt.then_body, dict(locals_), ret_ty)
            self._check_block(fn, stmt.else_body or [], dict(locals_), ret_ty)
        elif isinstance(stmt, (A.While, A.ForEach)):
            var = {n: T.ERROR for n in stmt.names} if isinstance(stmt, A.ForEach) else {}
            self._loops.append(False)
            self._check_block(fn, stmt.body, {**locals_, **var}, ret_ty)
            self._loops.pop()
        elif isinstance(stmt, A.With):
            var = {stmt.var: T.ERROR} if stmt.var is not None else {}
            self._check_block(fn, stmt.body, {**locals_, **var}, ret_ty)
        elif isinstance(stmt, A.MatchStmt):
            arms = ([(stmt.some_var, stmt.some_block), (None, stmt.none_block)] if stmt.style == "option"
                    else [(stmt.ok_var, stmt.ok_block), (stmt.err_var, stmt.err_block)])
            for bind, block in arms:
                self._check_block(fn, block or [], {**locals_, **({bind: T.ERROR} if bind else {})}, ret_ty)

    def _check_stmt(
        self,
        fn: A.FuncDef,
        stmt: A.Stmt,
        locals_: Dict[str, T.Type],
        ret_ty: T.Type,
    ) -> bool:
        self._reject_captured_assign(stmt)
        if isinstance(stmt, A.LocalFunc):
            inner = stmt.func
            if inner.name in locals_ or inner.name in self.const_map:
                raise CompileError(Diagnostic(
                    self.filename, inner.line, inner.col, 3,
                    f"`{inner.name}` is already defined in this function",
                ))
            params: List[Tuple[str, T.Type]] = []
            for p in inner.params:
                if any(p.name == n for n, _ in params):
                    raise CompileError(Diagnostic(self.filename, p.line, p.col, len(p.name),
                                                  f"duplicate parameter `{p.name}`"))
                params.append((p.name, self._resolve_type(p.type_expr)))
            ret = self._resolve_type(inner.return_type)
            info = self._check_closure(fn, stmt, inner.name, params, ret, inner.body, locals_,
                                       inner.name, inner.line, inner.col)
            locals_[inner.name] = info.type
            self.result.local_types[(self.current_module, fn.name, inner.name)] = info.type
            return False
        if isinstance(stmt, A.VarDecl):
            if stmt.name in locals_ and not (stmt.implicit and locals_[stmt.name] is T.INT) and (
                    not self._declares_again(stmt, locals_)):
                if stmt.implicit:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, len(stmt.name),
                        f"loop variable `{stmt.name}` is already declared as "
                        f"`{locals_[stmt.name]}`, not int",
                    ))
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.name),
                    f"variable `{stmt.name}` already declared", labels=self._declared(fn, stmt.name),
                ))
            declared = self._resolve_type(stmt.type_expr)
            if declared is T.VOID:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.name),
                    "variable type cannot be void",
                ))
            val_ty = self._check_expr_expect(fn, stmt.value, locals_, declared)
            if val_ty != declared:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.name),
                    f"type mismatch: declared `{declared}`, value has type `{val_ty}`",
                    help=conversion_hint(declared, val_ty),
                ))
            locals_[stmt.name] = declared
            self.result.local_types[(self.current_module, fn.name, stmt.name)] = declared
            self.result.decl_types[id(stmt)] = declared
            if not stmt.implicit:
                self._note_decl(stmt.name, stmt.line, stmt.col)
            return False

        if isinstance(stmt, A.Assign):
            if stmt.name not in locals_ and stmt.name in self.const_map:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.name),
                    f"cannot assign to constant `{stmt.name}`",
                ))
            if stmt.name not in locals_:
                return self._declare_by_assignment(fn, stmt, locals_)
            expected = locals_[stmt.name]
            val_ty = self._check_expr_expect(fn, stmt.value, locals_, expected)
            if val_ty != expected:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.name),
                    f"type mismatch in assignment to `{stmt.name}`: "
                    f"expected `{expected}`, found `{val_ty}`",
                    help=conversion_hint(expected, val_ty), labels=self._declared(fn, stmt.name),
                ))
            return False

        if isinstance(stmt, A.ExprStmt):
            self._check_expr(fn, stmt.expr, locals_)
            return self._never_returns(stmt.expr)

        if isinstance(stmt, A.ValueMatch):
            return self._check_value_match(fn, stmt, locals_, ret_ty)

        if isinstance(stmt, A.SelectStmt):
            return self._check_select(fn, stmt, locals_, ret_ty)

        if isinstance(stmt, A.Defer):
            self._in_defer += 1
            try:
                self._check_stmt(fn, stmt.stmt, locals_, ret_ty)
            finally:
                self._in_defer -= 1
            return False

        if isinstance(stmt, A.With):
            rt = self._check_expr(fn, stmt.expr, locals_)
            closable = rt is T.MUTEX or (
                isinstance(rt, T.ClassType) and "close" in rt.methods
                and len(self._member(rt, "close", stmt.line, stmt.col)[1].params) == 1
            )
            if not closable:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 4,
                    f"with needs a Mutex or a record with a `close(self)` method, found `{rt}`",
                ))
            self.result.with_types[id(stmt)] = rt
            body_locals = dict(locals_)
            if stmt.var is not None:
                if stmt.var in locals_:
                    raise CompileError(Diagnostic(self.filename, stmt.line, stmt.col, len(stmt.var),
                                                  f"variable `{stmt.var}` already declared",
                                                  labels=self._declared(fn, stmt.var)))
                body_locals[stmt.var] = rt
            return self._check_block(fn, stmt.body, body_locals, ret_ty)

        if isinstance(stmt, A.TupleAssign):
            vt = self._check_expr(fn, stmt.value, locals_)
            if not isinstance(vt, T.TupleType):
                raise CompileError(Diagnostic(self.filename, stmt.line, stmt.col, 1,
                                              f"cannot unpack `{vt}`"))
            if len(vt.elems) != len(stmt.names):
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 1,
                    f"cannot unpack a tuple of {len(vt.elems)} into {len(stmt.names)} names",
                ))
            for i, (name, et) in enumerate(zip(stmt.names, vt.elems, strict=True)):
                if name == "_":
                    continue
                if name in locals_:
                    if locals_[name] != et:
                        raise CompileError(Diagnostic(
                            self.filename, stmt.line, stmt.col, len(name),
                            f"type mismatch in assignment to `{name}`: "
                            f"expected `{locals_[name]}`, found `{et}`", labels=self._declared(fn, name),
                        ))
                    continue
                if name in self.const_map:
                    raise CompileError(Diagnostic(self.filename, stmt.line, stmt.col, len(name),
                                                  f"cannot assign to constant `{name}`"))
                locals_[name] = et
                self.result.local_types[(self.current_module, fn.name, name)] = et
                self.result.unpack_decls[(id(stmt), i)] = et
            return False

        if isinstance(stmt, A.IndexAssign):
            obj_ty = self._check_expr(fn, stmt.obj, locals_)
            if isinstance(obj_ty, T.ListType) or obj_ty in (T.STRING, T.BYTES):
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 1,
                    "lists, strings and Bytes are immutable: cannot assign through an index",
                ))
            if not isinstance(obj_ty, T.DictType):
                raise CompileError(Diagnostic(self.filename, stmt.line, stmt.col, 1,
                                              f"cannot index `{obj_ty}`"))
            self._check_dict_key(fn, obj_ty, stmt.index, locals_, stmt.line, stmt.col)
            val_ty = self._check_expr_expect(fn, stmt.value, locals_, obj_ty.value)
            if val_ty != obj_ty.value:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 1,
                    f"cannot assign `{val_ty}` to an element of {obj_ty}",
                ))
            return False

        if isinstance(stmt, A.FieldAssign):
            obj_ty = self._check_expr(fn, stmt.obj, locals_)
            _, fty = self._field_of(obj_ty, stmt.field, stmt.line, stmt.col)
            val_ty = self._check_expr_expect(fn, stmt.value, locals_, fty)
            if val_ty != fty:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, len(stmt.field),
                    f"cannot assign `{val_ty}` to field `{stmt.field}` of type `{fty}`",
                ))
            return False

        if isinstance(stmt, A.Return):
            if self._is_cell(fn):
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 6, "`return` is only possible in a function"))
            if ret_ty is T.NEVER:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 6,
                    "a function declared `-> Never` cannot return",
                ))
            if stmt.value is None:
                if ret_ty is not T.VOID:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 6,
                        f"function returns `{ret_ty}` but got bare `return`",
                    ))
                return True
            val_ty = self._check_expr_expect(fn, stmt.value, locals_, ret_ty)
            if ret_ty is T.VOID:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 6,
                    "void function cannot return a value",
                ))
            if val_ty != ret_ty:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 6,
                    f"return type mismatch: expected `{ret_ty}`, found `{val_ty}`",
                    help=conversion_hint(ret_ty, val_ty),
                    labels=[] if self._closure_stack else [
                        self._label(self.current_module, fn.return_type, 1, "the return type is declared here")],
                ))
            return True

        if isinstance(stmt, A.If):
            cond_ty = self._check_expr(fn, stmt.cond, locals_)
            if cond_ty is not T.BOOL:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 2,
                    f"if condition must be bool, found `{cond_ty}`",
                ))
            then_ret = self._check_block(fn, stmt.then_body, dict(locals_), ret_ty)
            else_ret = False
            if stmt.else_body:
                else_ret = self._check_block(fn, stmt.else_body, dict(locals_), ret_ty)
            return then_ret and else_ret

        if isinstance(stmt, A.While):
            cond_ty = self._check_expr(fn, stmt.cond, locals_)
            if cond_ty is not T.BOOL:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 5,
                    f"while condition must be bool, found `{cond_ty}`",
                ))
            self._loops.append(False)
            self._check_block(fn, stmt.body, dict(locals_), ret_ty)
            has_break = self._loops.pop()
            self._check_block(fn, stmt.update, dict(locals_), ret_ty)
            # `while true:` is left only by a `break` or a `return` (spec 95).
            return isinstance(stmt.cond, A.BoolLit) and stmt.cond.value and not has_break

        if isinstance(stmt, A.ForEach):
            targets = self._loop_targets(fn, stmt, locals_)
            for name, et in targets.items():
                if name in locals_ and locals_[name] != et:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 3,
                        f"loop variable `{name}` is already declared as "
                        f"`{locals_[name]}`, not `{et}`",
                    ))
            body_locals = {**locals_, **targets}
            self._loops.append(False)
            self._check_block(fn, stmt.body, body_locals, ret_ty)
            self._loops.pop()
            return False

        if isinstance(stmt, A.Break):
            if not self._loops:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 5,
                    "`break` used outside of a loop",
                ))
            self._loops[-1] = True
            return self._leaves_match_value()

        if isinstance(stmt, A.Continue):
            if not self._loops:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 8,
                    "`continue` used outside of a loop",
                ))
            return self._leaves_match_value()

        if isinstance(stmt, A.Yield):
            return self._check_yield(fn, stmt, locals_)

        if isinstance(stmt, A.Assert):
            cond_ty = self._check_expr(fn, stmt.cond, locals_)
            if cond_ty is not T.BOOL:
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 6,
                    f"assert condition must be bool, found `{cond_ty}`",
                ))
            if stmt.msg is not None:
                msg_ty = self._check_expr(fn, stmt.msg, locals_)
                if msg_ty is not T.STRING:
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 6,
                        f"assert message must be string, found `{msg_ty}`",
                    ))
            return False

        if isinstance(stmt, A.MatchStmt):
            tt = self._check_expr(fn, stmt.target, locals_)
            if stmt.style == "option":
                if not isinstance(tt, T.OptionType):
                    raise CompileError(Diagnostic(
                        self.filename, stmt.line, stmt.col, 5,
                        f"match target must be an Option, found `{tt}`",
                    ))
                # Some arm: bind some_var to the payload in a new locals scope.
                some_locals = dict(locals_)
                some_locals[stmt.some_var] = tt.inner
                some_ret = self._check_block(fn, stmt.some_block, some_locals, ret_ty)
                # None arm: no binding.
                none_ret = self._check_block(fn, stmt.none_block, dict(locals_), ret_ty)
                # match terminates in return iff both arms do.
                return some_ret and none_ret
            # style == "result"
            if not isinstance(tt, T.ResultType):
                raise CompileError(Diagnostic(
                    self.filename, stmt.line, stmt.col, 5,
                    f"match target must be a Result, found `{tt}`",
                ))
            ok_locals = dict(locals_)
            ok_locals[stmt.ok_var] = tt.ok
            ok_ret = self._check_block(fn, stmt.ok_block, ok_locals, ret_ty)
            err_locals = dict(locals_)
            err_locals[stmt.err_var] = tt.err
            err_ret = self._check_block(fn, stmt.err_block, err_locals, ret_ty)
            return ok_ret and err_ret

        raise CompileError(Diagnostic(
            self.filename, 0, 0, 1, f"internal: unknown stmt: {type(stmt).__name__}",
        ))

    # ---------- expressions ----------
    def _check_expr_expect(
        self,
        fn: A.FuncDef,
        expr: A.Expr,
        locals_: Dict[str, T.Type],
        expected: T.Type,
    ) -> T.Type:
        """Like _check_expr, but a bare `list_new()` takes the expected list
        type (spec 22), also through `list_push(list_new(), x)` chains. Used
        wherever the context knows the type it wants."""
        self._hint_expected(expr, expected, locals_)
        return self._check_expr(fn, expr, locals_)

    def _is_builtin_call(self, expr: A.Expr, name: str, locals_: Dict[str, T.Type]) -> bool:
        return (
            isinstance(expr, A.Call)
            and expr.module is None
            and expr.callee == name
            and name not in locals_
            and name not in self.class_map
        )

    def _hint_expected(self, expr: A.Expr, expected: T.Type, locals_: Dict[str, T.Type]) -> None:
        """Record the type an expression whose type is not fully determined
        by itself should take: `list_new()` / `[]` (spec 22, 29) and `None` /
        `Some` / `Ok` / `Err` (spec 30). Follows the list argument of nested
        `list_push` calls and both arms of a ternary."""
        if (isinstance(expr, (A.Lambda, A.Name, A.FieldAccess)) and isinstance(expected, T.FunctionType)
                or isinstance(expr, A.Call) and (expr.module is not None or not self._is_builtin(expr.callee))
                or isinstance(expr, (A.FieldAccess, A.CallValue)) and isinstance(expected, T.EnumType)
                or isinstance(expr, A.CallValue) and isinstance(expr.callee, A.FieldAccess)):
            # A lambda, a generic function that is called or used as a value,
            # or what makes a value of a generic type.
            self._type_hints[id(expr)] = expected
        if isinstance(expected, T.ListType) and (
            self._is_builtin_call(expr, "list_new", locals_) or isinstance(expr, (A.ListLit, A.ListComp))
        ):
            self._type_hints[id(expr)] = expected
        elif isinstance(expected, T.ListType) and self._is_builtin_call(expr, "list_push", locals_):
            assert isinstance(expr, A.Call)
            if expr.args:
                self._hint_expected(expr.args[0], expected, locals_)
        elif isinstance(expected, T.DictType) and (
            self._is_builtin_call(expr, "dict_new", locals_) or isinstance(expr, A.DictLit)
        ):
            self._type_hints[id(expr)] = expected
        elif isinstance(expected, T.PtrType) and any(
                self._is_builtin_call(expr, name, locals_) for name in ("ptr_null", "ptr_new", "ptr_cast", "ptr_from_addr")):
            self._type_hints[id(expr)] = expected
        elif isinstance(expected, T.ChannelType) and self._is_builtin_call(expr, "chan_new", locals_):
            self._type_hints[id(expr)] = expected
        elif isinstance(expected, T.TupleType) and isinstance(expr, A.TupleLit):
            self._type_hints[id(expr)] = expected
        elif isinstance(expr, A.Call) and any(
            self._is_builtin_call(expr, name, locals_)
            for name in (_CHECKED_ARITH if isinstance(expected, T.OptionType) else _SATURATING_ARITH)
        ):
            # The operands of checked_* / saturating_* are like those of `+`.
            want = expected.inner if isinstance(expected, T.OptionType) else expected
            for a in expr.args:
                self._hint_expected(a, want, locals_)
        elif isinstance(expected, T.OptionType) and isinstance(expr, (A.NoneExpr, A.SomeExpr)):
            self._type_hints[id(expr)] = expected
        elif isinstance(expected, T.ResultType) and isinstance(expr, (A.OkExpr, A.ErrExpr)):
            self._type_hints[id(expr)] = expected
        elif T.is_integer(expected) and isinstance(expr, A.IntLit):
            self._type_hints[id(expr)] = expected
        elif T.is_integer(expected) and isinstance(expr, A.UnaryOp) and expr.op in ("-", "~"):
            self._hint_expected(expr.operand, expected, locals_)
        elif T.is_integer(expected) and isinstance(expr, A.BinOp) and expr.op in _INT_RESULT_OPS:
            # `x: u8 = 1 + 2`: the literals take the expected integer type (spec 80).
            self._hint_expected(expr.left, expected, locals_)
            self._hint_expected(expr.right, expected, locals_)
        elif isinstance(expr, A.MatchExpr):
            self._type_hints[id(expr)] = expected
        elif isinstance(expr, A.IfExpr):
            self._hint_expected(expr.then, expected, locals_)
            self._hint_expected(expr.els, expected, locals_)

    def _check_expr(
        self,
        fn: A.FuncDef,
        expr: A.Expr,
        locals_: Dict[str, T.Type],
    ) -> T.Type:
        ty = self._infer_expr(fn, expr, locals_)
        self.result.expr_types[id(expr)] = ty
        return ty

    def _infer_expr(
        self,
        fn: A.FuncDef,
        expr: A.Expr,
        locals_: Dict[str, T.Type],
    ) -> T.Type:
        if isinstance(expr, A.IntLit):
            hint = self._type_hints.get(id(expr))
            ity = hint if isinstance(hint, T.IntType) else T.INT
            self._check_int_literal(expr, ity, id(expr) in self._negated_lits)
            return ity
        if isinstance(expr, A.ConstValue):
            return expr.type
        if isinstance(expr, A.FloatLit):
            return T.FLOAT
        if isinstance(expr, A.BoolLit):
            return T.BOOL
        if isinstance(expr, A.StringLit):
            return T.STRING
        if isinstance(expr, A.BytesLit):
            return T.BYTES
        if isinstance(expr, A.Name):
            if expr.name in locals_:
                self._note_use(expr.name)
                return locals_[expr.name]
            if expr.name in self.const_map:
                cdef, cty = self.const_map[expr.name]
                self.result.const_refs[id(expr)] = cdef
                return cty
            # A function used as a value (spec 21).
            ref: Optional[FuncKey] = None
            if (self.current_module, expr.name) in self.result.functions:
                ref = (self.current_module, expr.name)
            elif expr.name in self._from_env:
                ref = self._from_env[expr.name]
            if ref is not None and ref in self._generics:
                return self._generic_value(expr, ref)
            if ref is not None:
                self.result.func_refs[id(expr)] = ref
                return self._func_value_type(ref)
            if expr.name in BUILTIN_FUNCS:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, len(expr.name),
                    f"cannot use builtin `{expr.name}` as a value",
                ))
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(expr.name),
                f"undefined variable: {expr.name}",
                help=did_you_mean(expr.name, self._value_names(locals_)),
            ))
        if isinstance(expr, A.Lambda):
            ft = self._type_hints.get(id(expr))
            if not isinstance(ft, T.FunctionType):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 6,
                    "cannot infer the parameter types of this lambda",
                    help="use it where a Callable type is expected: an argument, a variable "
                         "declared with a Callable type, or a return value",
                ))
            if len(expr.params) != len(ft.params):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 6,
                    f"lambda takes {len(expr.params)} parameter(s) but `{ft}` has {len(ft.params)}",
                ))
            if len(set(expr.params)) != len(expr.params):
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 6,
                                              "duplicate lambda parameter"))
            body: List[A.Stmt] = (
                [A.ExprStmt(expr.body, expr.line, expr.col)] if ft.ret is T.VOID
                else [A.Return(expr.body, expr.line, expr.col)]
            )
            info = self._check_closure(fn, expr, "lambda", list(zip(expr.params, ft.params)), ft.ret,
                                       body, locals_, None, expr.line, expr.col)
            return info.type
        if isinstance(expr, A.UnaryOp):
            if expr.op == "-" and isinstance(expr.operand, A.IntLit):
                self._negated_lits.add(id(expr.operand))   # `-128` fits in i8
            inner = self._check_expr(fn, expr.operand, locals_)
            if expr.op == "-":
                if isinstance(inner, T.IntType) and not inner.signed:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 1,
                        f"unary `-` cannot be applied to unsigned `{inner}`",
                        help="subtract from zero to wrap around: `0 - x`",
                    ))
                if not T.is_numeric(inner):
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 1,
                        f"unary `-` requires int or float, found `{inner}`",
                    ))
                return inner
            if expr.op == "not":
                if inner is not T.BOOL:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 3,
                        f"`not` requires bool, found `{inner}`",
                    ))
                return T.BOOL
            if expr.op == "~":
                if not T.is_integer(inner):
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 1,
                        f"unary `~` requires an integer, found `{inner}`",
                    ))
                return inner
            raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                          f"internal: unknown unary op {expr.op}"))
        if isinstance(expr, A.BinOp):
            op = expr.op
            if op in ("in", "not in"):
                return self._check_in(fn, expr, locals_)
            lt, rt = (self._check_eq_operands if op in ("==", "!=") else self._check_operands)(
                fn, expr.left, expr.right, locals_)
            if op == "+" and lt == rt and lt in (T.STRING, T.BYTES):
                return lt
            if op in ("+", "-", "*", "/", "%"):
                if lt != rt:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"operator `{op}` requires same type on both sides, "
                        f"found `{lt}` and `{rt}`",
                        help=conversion_hint(lt, rt),
                    ))
                if not T.is_numeric(lt):
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"operator `{op}` requires int or float, found `{lt}`",
                    ))
                return lt
            if op in ("&", "|", "^", "<<", ">>"):
                if not T.is_integer(lt) or lt != rt:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"operator `{op}` requires the same integer type on both sides, "
                        f"found `{lt}` and `{rt}`",
                        help=conversion_hint(lt, rt) if T.is_integer(lt) else None,
                    ))
                return lt
            if op in ("==", "!="):
                if lt != rt:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"`{op}` requires same type, found `{lt}` and `{rt}`",
                    ))
                bad = T.not_comparable(lt)
                if bad is not None:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"cannot compare `{lt}` with `{op}`" + _because(lt, bad),
                    ))
                return T.BOOL
            if op in ("<", "<=", ">", ">="):
                if lt != rt or not T.is_ordered(lt):
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"`{op}` requires int or float on both sides, or two strings, "
                        f"found `{lt}` and `{rt}`",
                    ))
                return T.BOOL
            if op in ("and", "or"):
                if lt is not T.BOOL or rt is not T.BOOL:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(op),
                        f"`{op}` requires bool on both sides, found `{lt}` and `{rt}`",
                    ))
                return T.BOOL
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(op),
                f"internal: unknown binary op `{op}`",
            ))
        if isinstance(expr, A.Call):
            return self._check_call(fn, expr, locals_)
        if isinstance(expr, A.FieldAccess):
            enum_ty = self._enum_of(expr.obj, locals_)
            if enum_ty is not None:
                return self._enum_variant(enum_ty, expr)
            static_cls = self._class_of(expr.obj, locals_)
            if static_cls is not None:
                # `Class.f` used as a value (spec 98)
                fkey = self._static_method(static_cls, expr.field, expr.line, expr.col)
                if static_cls.params:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, len(expr.field),
                        f"static method `{expr.field}` of the generic class `{static_cls}` cannot be used as a value",
                        help="use a lambda that calls it",
                    ))
                self.result.func_refs[id(expr)] = fkey
                return self._func_value_type(fkey)
        if (
            isinstance(expr, A.FieldAccess)
            and isinstance(expr.obj, A.Name)
            and expr.obj.name not in locals_
            and expr.obj.name in self._import_env
        ):
            real_mod = self._import_env[expr.obj.name]
            self._require_public(real_mod, expr.field, expr.line, expr.col, len(expr.field))
            qconst = self._consts_by_module.get(real_mod, {}).get(expr.field)
            if qconst is not None:  # `mod.NAME` (spec 35)
                self.result.const_refs[id(expr)] = qconst[0]
                return qconst[1]
            # `mod.f` used as a value (spec 21).
            key: FuncKey = (real_mod, expr.field)
            if key not in self.result.functions:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, len(expr.field),
                    f"module '{expr.obj.name}' has no function `{expr.field}`",
                    help=did_you_mean(expr.field, self._visible(real_mod, [
                        *self._module_funcs(real_mod), *self._consts_by_module.get(real_mod, {})])),
                ))
            if key in self._generics:
                return self._generic_value(expr, key)
            self.result.func_refs[id(expr)] = key
            return self._func_value_type(key)
        if isinstance(expr, A.ListComp):
            return self._check_list_comp(fn, expr, locals_)
        if isinstance(expr, A.StarArg):
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, 1, "`*` can only give the arguments for a `*` parameter"))
        if isinstance(expr, A.ListLit):
            lhint = self._type_hints.get(id(expr))
            hint = lhint if isinstance(lhint, T.ListType) else None
            if not expr.elems:
                return hint or T.LIST_INT
            elem_hint: Optional[T.Type] = hint.elem if hint else None
            first = (
                self._check_expr_expect(fn, expr.elems[0], locals_, elem_hint)
                if elem_hint else self._check_expr(fn, expr.elems[0], locals_)
            )
            if first is T.VOID:
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                              "list elements cannot be void"))
            for i, e in enumerate(expr.elems, start=1):
                et = self._check_expr_expect(fn, e, locals_, first) if i > 1 else first
                want = elem_hint or first
                if expr.rest is not None and et != want:
                    raise CompileError(Diagnostic(
                        self.filename, e.line, e.col, 1,
                        f"an argument for `*{expr.rest}` must be `{want}`, found `{et}`",
                        help=conversion_hint(want, et) or (
                            f"pass a list as `*xs`, with xs: List[{want}]" if et == T.list_of(want) else None),
                    ))
                if et != first:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 1,
                        f"list element {i} must be {first}, found `{et}`",
                    ))
            return T.list_of(first)
        if isinstance(expr, A.TupleLit):
            thint = self._type_hints.get(id(expr))
            hints = thint.elems if isinstance(thint, T.TupleType) and len(thint.elems) == len(expr.elems) else None
            elems: List[T.Type] = []
            for i, e in enumerate(expr.elems):
                et = (self._check_expr_expect(fn, e, locals_, hints[i]) if hints
                      else self._check_expr(fn, e, locals_))
                if et is T.VOID:
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  "tuple elements cannot be void"))
                elems.append(et)
            return T.TupleType(elems)
        if isinstance(expr, A.DictLit):
            hint = self._type_hints.get(id(expr))
            dhint = hint if isinstance(hint, T.DictType) else None
            if not expr.keys:
                if dhint is None:
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 2,
                        "cannot infer the type of {}; give the variable a Dict type",
                    ))
                return dhint
            kt = (self._check_expr_expect(fn, expr.keys[0], locals_, dhint.key) if dhint
                  else self._check_expr(fn, expr.keys[0], locals_))
            self._require_hashable(kt, expr.line, expr.col, 1)
            vt = (self._check_expr_expect(fn, expr.values[0], locals_, dhint.value) if dhint
                  else self._check_expr(fn, expr.values[0], locals_))
            if vt is T.VOID:
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                              "Dict values cannot be void"))
            for i, (k, v) in enumerate(zip(expr.keys[1:], expr.values[1:], strict=True), start=2):
                if self._check_expr_expect(fn, k, locals_, kt) != kt:
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  f"dict key {i} must be {kt}"))
                if self._check_expr_expect(fn, v, locals_, vt) != vt:
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  f"dict value {i} must be {vt}"))
            return T.DictType(kt, vt)
        if isinstance(expr, A.Index):
            obj_ty = self._check_expr(fn, expr.obj, locals_)
            if isinstance(obj_ty, T.TupleType):
                ix = expr.index
                neg = isinstance(ix, A.UnaryOp) and ix.op == "-" and isinstance(ix.operand, A.IntLit)
                if not (isinstance(ix, A.IntLit) or neg):
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  "tuple index must be an integer literal"))
                raw = -ix.operand.value if neg else ix.value  # type: ignore[union-attr]
                n = len(obj_ty.elems)
                pos = raw + n if raw < 0 else raw
                if not 0 <= pos < n:
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  f"tuple index {raw} out of range for {obj_ty}"))
                self.result.tuple_index[id(expr)] = pos
                return obj_ty.elems[pos]
            if isinstance(obj_ty, T.DictType):
                self._check_dict_key(fn, obj_ty, expr.index, locals_, expr.line, expr.col)
                return obj_ty.value
            if not (isinstance(obj_ty, T.ListType) or obj_ty in (T.STRING, T.BYTES)):
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                              f"cannot index `{obj_ty}`"))
            if self._check_expr(fn, expr.index, locals_) is not T.INT:
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                              "index must be int"))
            if obj_ty is T.BYTES:
                return T.U8
            return obj_ty.elem if isinstance(obj_ty, T.ListType) else T.STRING
        if isinstance(expr, A.Slice):
            obj_ty = self._check_expr(fn, expr.obj, locals_)
            if not (isinstance(obj_ty, T.ListType) or obj_ty in (T.STRING, T.BYTES)):
                raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                              f"cannot slice `{obj_ty}`"))
            for bound in (expr.start, expr.stop):
                if bound is not None and self._check_expr(fn, bound, locals_) is not T.INT:
                    raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 1,
                                                  "slice bounds must be int"))
            return obj_ty
        if isinstance(expr, A.CallValue) and isinstance(expr.callee, A.FieldAccess):
            # `e.m(...)`: a method call if e's class has a method m (spec 33).
            recv = expr.callee
            enum_ty = self._enum_of(recv.obj, locals_)
            if enum_ty is not None:
                # `mod.Enum.Variant(...)`
                return self._check_variant_call(fn, id(expr), enum_ty, recv.field, expr.args,
                                                expr.line, expr.col, locals_)
            static_cls = self._class_of(recv.obj, locals_)
            if static_cls is not None:
                # `mod.Class.f(...)`
                return self._check_static_call(fn, id(expr), static_cls, recv.field, expr.args,
                                               expr.line, expr.col, locals_)
            recv_ty = self._check_expr(fn, recv.obj, locals_)
            if recv.field in self.methods_of(recv_ty):
                return self._check_method_call(fn, id(expr), recv_ty, recv.field, expr.args,
                                               expr.line, expr.col, locals_)
            if isinstance(recv_ty, T.ClassType) and recv_ty.field_index(recv.field) is None:
                raise self._no_member(recv_ty, recv.field, expr.line, expr.col)
            _, fty = self._field_of(recv_ty, recv.field, recv.line, recv.col)
            self.result.expr_types[id(recv)] = fty
            return self._check_fn_value_call(fn, fty, expr.args, "function value",
                                             expr.line, expr.col, locals_)
        if isinstance(expr, A.CallValue):
            callee_ty = self._check_expr(fn, expr.callee, locals_)
            return self._check_fn_value_call(fn, callee_ty, expr.args, "function value",
                                             expr.line, expr.col, locals_)
        if isinstance(expr, A.FieldAccess):
            obj_ty = self._check_expr(fn, expr.obj, locals_)
            if isinstance(obj_ty, T.ClassType) and expr.field in obj_ty.methods:
                # `p.m` as a value: the method with `p` already given (spec 98).
                mkey, msig = self._member(obj_ty, expr.field, expr.line, expr.col)
                self.result.method_refs[id(expr)] = mkey
                return T.FunctionType([pt for _, pt in msig.params[1:]], msig.return_type)
            if expr.field in self.methods_of(obj_ty):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, len(expr.field),
                    f"method `{expr.field}` of `{obj_ty}` cannot be used as a value",
                    help="only the methods of a record can; use a lambda that calls it",
                ))
            _, fty = self._field_of(obj_ty, expr.field, expr.line, expr.col)
            return fty
        if isinstance(expr, A.SpawnExpr):
            # The target is a call of a user function, a method, or a function
            # value (spec 86); not of a builtin or a constructor.
            call = expr.call
            owner: Optional[A.Expr] = None   # `X` in `X.name(...)`
            if isinstance(call, A.Call) and call.module is not None:
                owner = A.Name(call.module, call.line, call.col)
            elif isinstance(call, A.CallValue) and isinstance(call.callee, A.FieldAccess):
                owner = call.callee.obj
            if owner is not None and self._enum_of(owner, locals_) is not None:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 5, "cannot spawn a constructor",
                ))
            if isinstance(call, A.Call) and (owner is None or self._class_of(owner, locals_) is None) and not (
                call.module in locals_ if call.module is not None
                else isinstance(locals_.get(call.callee), T.FunctionType)
            ):
                if call.module is None and self._is_builtin(call.callee):
                    raise CompileError(Diagnostic(
                        self.filename, expr.line, expr.col, 5,
                        f"cannot spawn the builtin `{call.callee}`",
                    ))
                self._resolve_user_func(call)  # raises on undefined / unimported
            return T.FutureType(self._check_expr(fn, call, locals_))
        if isinstance(expr, A.AwaitExpr):
            tgt = self._check_expr(fn, expr.target, locals_)
            if not isinstance(tgt, T.FutureType):
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 5,
                    f"`await` requires a Future, found `{tgt}`",
                ))
            return tgt.inner
        if isinstance(expr, A.TryExpr):
            return self._check_try(fn, expr, locals_)
        if isinstance(expr, (A.SomeExpr, A.NoneExpr, A.OkExpr, A.ErrExpr)):
            return self._check_variant(fn, expr, locals_)
        if isinstance(expr, A.FormatExpr):
            return self._check_format(fn, expr, locals_)
        if isinstance(expr, A.MatchExpr):
            return self._check_match_expr(fn, expr, locals_)
        if isinstance(expr, A.IfExpr):
            ct = self._check_expr(fn, expr.cond, locals_)
            if ct is not T.BOOL:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 2,
                    f"conditional expression requires bool condition, found `{ct}`",
                ))
            tt = self._check_expr(fn, expr.then, locals_)
            et = self._check_expr(fn, expr.els, locals_)
            if tt != et:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, 2,
                    f"conditional expression branches must have the same type, "
                    f"found `{tt}` and `{et}`",
                ))
            return tt
        raise CompileError(Diagnostic(
            self.filename, 0, 0, 1, f"internal: unknown expr {type(expr).__name__}",
        ))

    def _resolve_user_func(self, call: A.Call) -> FuncKey:
        """Resolve a (qualified or unqualified) call to a user function key, or
        raise. Does not type-check arguments. Records the result in
        call_resolution for irgen."""
        if call.module is not None:
            # Qualified call `q.func`: `q` must be a visible import qualifier
            # (a module name or an `as` alias); builtins can never be qualified.
            if call.module not in self._import_env:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.module),
                    f"module '{call.module}' is not imported here",
                ))
            real_module = self._import_env[call.module]
            key: FuncKey = (real_module, call.callee)
            self._require_public(real_module, call.callee, call.line, call.col,
                                 len(call.module) + 1 + len(call.callee))
            if key not in self.result.functions:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"module '{call.module}' has no function `{call.callee}`",
                    help=did_you_mean(call.callee, self._visible(real_module, self._module_funcs(real_module))),
                ))
        elif call.callee in self._from_env:
            # Unqualified call to a `from x import y` name.
            key = self._from_env[call.callee]
        else:
            # Unqualified call: a function in the current module.
            key = (self.current_module, call.callee)
            if key not in self.result.functions:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"undefined function: {call.callee}",
                    help=did_you_mean(call.callee, [*self._module_funcs(self.current_module),
                                                    *self._from_env, *BUILTIN_FUNCS,
                                                    *self.class_map]),
                ))
        self.result.call_resolution[id(call)] = key
        return key

    def _bind_args(self, args: List[A.Expr], params: List[A.Param], what: str,
                   line: int, col: int) -> List[A.Expr]:
        """Resolve keyword arguments and defaults into one positional list in
        parameter order (spec 41). Too many positional arguments are left for
        the caller's arity check."""
        if params and params[-1].variadic:
            return self._bind_variadic(args, params, what, line, col)
        positional = [a for a in args if not isinstance(a, A.KeywordArg)]
        keywords = [a for a in args if isinstance(a, A.KeywordArg)]
        if not keywords and all(p.default is None for p in params[len(positional):]):
            return positional
        if len(positional) > len(params):
            return positional
        slots: List[Optional[A.Expr]] = list(positional) + [None] * (len(params) - len(positional))
        names = [p.name for p in params]
        for kw in keywords:
            if kw.name not in names:
                raise CompileError(Diagnostic(self.filename, kw.line, kw.col, len(kw.name),
                                              f"`{what}` got an unexpected keyword argument `{kw.name}`"))
            i = names.index(kw.name)
            if slots[i] is not None:
                raise CompileError(Diagnostic(self.filename, kw.line, kw.col, len(kw.name),
                                              f"`{what}` got multiple values for argument `{kw.name}`"))
            slots[i] = kw.value
        out: List[A.Expr] = []
        for p, a in zip(params, slots, strict=True):
            if a is None:
                if p.default is None:
                    raise CompileError(Diagnostic(self.filename, line, col, len(what),
                                                  f"`{what}` missing argument `{p.name}`"))
                a = p.default
            out.append(a)
        return out

    def _bind_variadic(self, args: List[A.Expr], params: List[A.Param], what: str,
                       line: int, col: int) -> List[A.Expr]:
        """The same when the last parameter is `*rest` (spec 116): the
        remaining positional arguments become a list."""
        fixed, rest = params[:-1], params[-1]
        positional: List[A.Expr] = [a for a in args if not isinstance(a, A.KeywordArg)]
        extra = positional[len(fixed):]
        for a in args:
            if isinstance(a, A.StarArg) and [id(a)] != [id(e) for e in extra]:
                raise CompileError(Diagnostic(
                    self.filename, a.line, a.col, 1,
                    f"`*` must give all the arguments for `*{rest.name}` of `{what}`",
                    help="put the other values in the list too",
                ))
            if isinstance(a, A.KeywordArg) and a.name == rest.name:
                raise CompileError(Diagnostic(
                    self.filename, a.line, a.col, len(a.name),
                    f"`*{rest.name}` of `{what}` cannot be passed by name", help="use `*` and a list as the last argument",
                ))
        named = [a for a in args if isinstance(a, A.KeywordArg)]
        bound = self._bind_args(positional[:len(fixed)] + named, fixed, what, line, col)
        if len(bound) < len(fixed):
            raise CompileError(Diagnostic(self.filename, line, col, len(what),
                                          f"`{what}` missing argument `{fixed[len(bound)].name}`"))
        if extra and isinstance(extra[0], A.StarArg):
            return [*bound, extra[0].value]
        at = extra[0] if extra else None
        return [*bound, A.ListLit(extra, at.line if at else line, at.col if at else col, rest.name)]

    def _reject_keywords(self, args: List[A.Expr], what: str) -> None:
        for a in args:
            if isinstance(a, A.KeywordArg):
                raise CompileError(Diagnostic(
                    self.filename, a.line, a.col, len(a.name),
                    f"`{what}` does not take keyword arguments",
                ))

    def _check_call(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        # Calls through function values (spec 21) come first: locals shadow
        # functions, builtins, and import qualifiers.
        if call.module is not None and call.module in locals_:
            self._note_use(call.module)
            recv_ty = locals_[call.module]
            if call.callee in self.methods_of(recv_ty):
                # `x.m(...)`: a method call (spec 33).
                return self._check_method_call(fn, id(call), recv_ty, call.callee, call.args,
                                               call.line, call.col, locals_)
            if isinstance(recv_ty, T.ClassType) and recv_ty.field_index(call.callee) is None:
                raise self._no_member(recv_ty, call.callee, call.line, call.col)
            # `r.f(...)`: call the function stored in field f of record r.
            cls, fty = self._field_of(recv_ty, call.callee, call.line, call.col)
            self.result.field_fn_calls[id(call)] = cls
            return self._check_fn_value_call(fn, fty, call.args, call.callee,
                                             call.line, call.col, locals_)
        if call.module is None and isinstance(locals_.get(call.callee), T.FunctionType):
            self._note_use(call.callee)
            self.result.local_fn_calls.add(id(call))
            self.result.local_fn_call_types[id(call)] = locals_[call.callee]
            return self._check_fn_value_call(fn, locals_[call.callee], call.args, call.callee,
                                             call.line, call.col, locals_)
        # Qualified calls (`mod.func`) are always user functions; skip the
        # builtin dispatch entirely. See spec 17.
        if call.module is not None:
            enum_ty = self._enum_of(A.Name(call.module, call.line, call.col), locals_)
            if enum_ty is not None:
                return self._check_variant_call(fn, id(call), enum_ty, call.callee, call.args,
                                                call.line, call.col, locals_)
            static_cls = self._class_of(A.Name(call.module, call.line, call.col), locals_)
            if static_cls is not None:
                # `Class.f(...)` (spec 98)
                return self._check_static_call(fn, id(call), static_cls, call.callee, call.args,
                                               call.line, call.col, locals_)
            real = self._import_env.get(call.module)
            if real:
                self._require_public(real, call.callee, call.line, call.col, len(call.module) + 1 + len(call.callee))
            qcls = self._classes_by_module.get(real, {}).get(call.callee) if real else None
            if qcls is not None:
                return self._check_constructor(fn, call, locals_, qcls)
            return self._check_user_call(fn, call, locals_)
        if call.callee in self.class_map:
            return self._check_constructor(fn, call, locals_, self.class_map[call.callee])
        if call.callee in _SHADOWABLE and not self._is_builtin(call.callee):
            return self._check_user_call(fn, call, locals_)
        if call.callee in _PAIRING:
            return self._check_pairing(fn, call, locals_)
        if call.callee in _PAYLOAD:
            return self._check_payload_builtin(fn, call, locals_)
        if call.callee in BUILTIN_FUNCS:
            self._reject_keywords(call.args, call.callee)
        # Builtin: print accepts any printable.
        if call.callee == "print":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, 5,
                    f"print takes exactly 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            self._require_printable(at, "print does not support", call)
            return T.VOID
        # Builtin: str(x) -> string, for what print accepts (specs 26 and 88).
        if call.callee == "str":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, 3,
                    f"str takes 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            self._require_printable(at, "str does not support", call)
            return T.STRING
        # Builtin: len(string|Bytes|List[int]) -> int.
        # Builtin: assert_eq(a, b) for values with `==` and str() (specs 68 and 88).
        if call.callee == "assert_eq":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"assert_eq takes 2 arguments, got {len(call.args)}",
                ))
            if self._takes_type(call.args[0], locals_) and not self._takes_type(call.args[1], locals_):
                rt = self._check_expr(fn, call.args[1], locals_)
                lt = self._check_expr_expect(fn, call.args[0], locals_, rt)
            else:
                lt = self._check_expr(fn, call.args[0], locals_)
                rt = self._check_expr_expect(fn, call.args[1], locals_, lt)
            # Both values are shown on failure, so they must be printable too.
            self._require_printable(lt, "assert_eq does not support", call)
            if rt != lt:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"assert_eq arguments differ in type: `{lt}` and `{rt}`",
                    help=conversion_hint(lt, rt),
                ))
            return T.VOID
        if call.callee == "len":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, 3,
                    f"len takes exactly 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.STRING and at is not T.BYTES and not isinstance(
                at, (T.ListType, T.DictType, T.ChannelType)
            ):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, 3,
                    f"len argument must be string, Bytes, a List or a Dict, found `{at}`",
                ))
            return T.INT
        # Builtin: bytes_from_str(string) -> Bytes.
        if call.callee == "bytes_from_str":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"bytes_from_str takes exactly 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.STRING:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"bytes_from_str argument must be string, found `{at}`",
                ))
            return T.BYTES
        # Builtin: str_from_bytes(Bytes) -> string.
        if call.callee == "str_from_bytes":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"str_from_bytes takes exactly 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.BYTES:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"str_from_bytes argument must be Bytes, found `{at}`",
                ))
            return T.STRING
        if call.callee in _DICT_BUILTINS:
            return self._check_dict_builtin(fn, call, locals_)
        if call.callee in ("chan_new", "chan_send", "chan_recv", "chan_close"):
            return self._check_chan_builtin(fn, call, locals_)
        if call.callee in ("cancel", "cancelled", "is_done", "await_timeout"):
            return self._check_future_control(fn, call, locals_)
        if call.callee in _CHECKED_ARITH or call.callee in _SATURATING_ARITH:
            return self._check_overflow_arith(fn, call, locals_)
        if call.callee in ("await_all", "await_any"):
            if len(call.args) != 1:
                raise CompileError(Diagnostic(self.filename, call.line, call.col, len(call.callee),
                                              f"{call.callee} takes 1 argument, got {len(call.args)}"))
            lt = self._check_expr(fn, call.args[0], locals_)
            if not (isinstance(lt, T.ListType) and isinstance(lt.elem, T.FutureType)
                    and lt.elem.inner is not T.VOID):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} argument must be a List of Futures with a value, found `{lt}`",
                ))
            inner = lt.elem.inner
            return T.list_of(inner) if call.callee == "await_all" else T.TupleType([T.INT, inner])
        if call.callee in _CONVERSIONS:
            accepted, ret, names = _CONVERSIONS[call.callee]
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} takes 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at not in accepted:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} argument must be {names}, found `{at}`",
                ))
            return ret
        if call.callee in SIMPLE_BUILTIN_SIGS:
            params, ret = SIMPLE_BUILTIN_SIGS[call.callee]
            if len(call.args) != len(params):
                noun = "argument" if len(params) == 1 else "arguments"
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} takes {len(params)} {noun}, got {len(call.args)}",
                ))
            for i, (arg, want) in enumerate(zip(call.args, params, strict=True), start=1):
                at = self._check_expr_expect(fn, arg, locals_, want)
                if at != want:
                    raise CompileError(Diagnostic(
                        self.filename, call.line, call.col, len(call.callee),
                        f"{call.callee} argument {i} must be {want}, found `{at}`",
                    ))
            return ret
        # C pointers (spec 81): ptr_null() takes the expected ptr type.
        if call.callee in ("ptr_null", "ptr_is_null"):
            want = 0 if call.callee == "ptr_null" else 1
            if len(call.args) != want:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} takes {want} argument{'s' if want != 1 else ''}, got {len(call.args)}",
                ))
            if call.callee == "ptr_null":
                hint = self._type_hints.get(id(call))
                return hint if isinstance(hint, T.PtrType) else T.PtrType(T.VOID)
            at = self._check_expr(fn, call.args[0], locals_)
            if not isinstance(at, T.PtrType):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"ptr_is_null argument must be a ptr, found `{at}`",
                ))
            return T.BOOL
        if call.callee in _PTR_MEMORY:
            return self._check_ptr_memory(fn, call, locals_)
        # Builtin: list_new() -> List[T]. With no expected type (see
        # _check_expr_expect) it is List[int], as before spec 22.
        if call.callee == "list_new":
            if len(call.args) != 0:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_new takes no arguments, got {len(call.args)}",
                ))
            hint = self._type_hints.get(id(call))
            return hint if isinstance(hint, T.ListType) else T.LIST_INT
        # Builtin: list_push(List[T], T) -> List[T].
        if call.callee == "list_push":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_push takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            if not isinstance(t0, T.ListType):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_push first argument must be a List, found `{t0}`",
                ))
            t1 = self._check_expr_expect(fn, call.args[1], locals_, t0.elem)
            if t1 != t0.elem:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_push second argument must be {t0.elem}, found `{t1}`",
                ))
            return t0
        # Builtin: list_at(List[T], int) -> T.
        if call.callee == "list_at":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if not isinstance(t0, T.ListType):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at first argument must be a List, found `{t0}`",
                ))
            if t1 is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at second argument must be int, found `{t1}`",
                ))
            return t0.elem
        # Builtin: list_at_opt(List[int], int) -> Option[int].
        if call.callee == "list_at_opt":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at_opt takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if t0 is not T.LIST_INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at_opt first argument must be List[int], found `{t0}`",
                ))
            if t1 is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"list_at_opt second argument must be int, found `{t1}`",
                ))
            return T.OPTION_INT
        # Builtin: tcp_listen(int) -> int.
        if call.callee == "tcp_listen":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"tcp_listen takes 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"tcp_listen argument must be int, found `{at}`",
                ))
            return T.INT
        # Builtin: tcp_accept(int) -> int.
        if call.callee == "tcp_accept":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"tcp_accept takes 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"tcp_accept argument must be int, found `{at}`",
                ))
            return T.INT
        # Builtin: read(int, int) -> Bytes.
        if call.callee == "read":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"read takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if t0 is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"read first argument must be int, found `{t0}`",
                ))
            if t1 is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"read second argument must be int, found `{t1}`",
                ))
            return T.BYTES
        # Builtin: write(int, Bytes) -> int.
        if call.callee == "write":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"write takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if t0 is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"write first argument must be int, found `{t0}`",
                ))
            if t1 is not T.BYTES:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"write second argument must be Bytes, found `{t1}`",
                ))
            return T.INT
        # Builtin: close(int) -> int.
        if call.callee == "close":
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"close takes 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.INT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"close argument must be int, found `{at}`",
                ))
            return T.INT
        # Builtin: file_open(string, string) -> int.
        if call.callee == "file_open":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"file_open takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if t0 is not T.STRING:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"file_open first argument must be string, found `{t0}`",
                ))
            if t1 is not T.STRING:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"file_open second argument must be string, found `{t1}`",
                ))
            return T.INT
        # Builtin math: unary float -> float (LLVM intrinsics).
        if call.callee in ("sqrt", "floor", "ceil", "exp", "log", "sin", "cos", "fabs"):
            if len(call.args) != 1:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} takes exactly 1 argument, got {len(call.args)}",
                ))
            at = self._check_expr(fn, call.args[0], locals_)
            if at is not T.FLOAT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"{call.callee} argument must be float, found `{at}`",
                ))
            return T.FLOAT
        # Builtin math: pow(float, float) -> float.
        if call.callee == "pow":
            if len(call.args) != 2:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"pow takes 2 arguments, got {len(call.args)}",
                ))
            t0 = self._check_expr(fn, call.args[0], locals_)
            t1 = self._check_expr(fn, call.args[1], locals_)
            if t0 is not T.FLOAT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"pow first argument must be float, found `{t0}`",
                ))
            if t1 is not T.FLOAT:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"pow second argument must be float, found `{t1}`",
                ))
            return T.FLOAT
        return self._check_user_call(fn, call, locals_)

    def _check_constructor(
        self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type], cls: _UserType
    ) -> T.Type:
        """`ClassName(args...)`: one positional argument per field (spec 20);
        fields may also be passed by keyword (spec 41)."""
        if isinstance(cls, T.EnumType):
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                f"enum `{cls.name}` cannot be called; use one of its variants, "
                f"like `{call.callee}.{cls.variants[0]}`",
            ))
        field_params = [A.Param(fname, A.TypeName("int", 0, 0), call.line, call.col, cls.defaults.get(fname))
                        for fname, _ in cls.fields]
        call.args = self._bind_args(call.args, field_params, str(cls), call.line, call.col)
        if len(call.args) != len(cls.fields):
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                f"{cls} takes {len(cls.fields)} arguments, got {len(call.args)}",
            ))
        if cls.params:
            made = self._infer_user_type(fn, cls, [t for _, t in cls.fields], call.args, call.callee, id(call),
                                         call.line, call.col, locals_, [p.default for p in field_params])
            assert isinstance(made, T.ClassType)
            self.result.constructor_calls[id(call)] = made
            return made
        for i, (arg, (fname, fty)) in enumerate(zip(call.args, cls.fields, strict=True), start=1):
            at = self._check_expr_expect(fn, arg, locals_, fty)
            if at != fty:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"field {i} (`{fname}`) of {cls} must be {fty}, found `{at}`",
                ))
        self.result.constructor_calls[id(call)] = cls
        return cls

    def _value_names(self, locals_: Dict[str, T.Type]) -> List[str]:
        """Names a bare identifier could refer to here (for did-you-mean)."""
        return [*locals_, *self.const_map, *self._from_env,
                *self._module_funcs(self.current_module)]

    def _module_funcs(self, module: str) -> List[str]:
        return [name for (mod, name) in self.result.functions
                if mod == module and "." not in name and "$" not in name]

    @staticmethod
    def _members(cls: T.ClassType) -> List[str]:
        return [*(f for f, _ in cls.fields), *cls.methods]

    def _enum_of(self, obj: A.Expr, locals_: Dict[str, T.Type]) -> Optional[T.EnumType]:
        """The enum `obj` names (`Enum` or `mod.Enum`) when it is one, for a
        variant access `obj.Variant` (spec 77)."""
        found = self._type_named(obj, locals_)
        return found if isinstance(found, T.EnumType) else None

    def _class_of(self, obj: A.Expr, locals_: Dict[str, T.Type]) -> Optional[T.ClassType]:
        """The class `obj` names, for a static method `obj.f` (spec 98)."""
        found = self._type_named(obj, locals_)
        return found if isinstance(found, T.ClassType) else None

    def _type_named(self, obj: A.Expr, locals_: Dict[str, T.Type]) -> Optional[_UserType]:
        found: Optional[_UserType] = None
        if isinstance(obj, A.Name) and obj.name not in locals_:
            found = self.class_map.get(obj.name)
        elif (isinstance(obj, A.FieldAccess) and isinstance(obj.obj, A.Name)
              and obj.obj.name not in locals_ and obj.obj.name in self._import_env):
            real = self._import_env[obj.obj.name]
            self._require_public(real, obj.field, obj.line, obj.col, len(obj.field))
            found = self._classes_by_module.get(real, {}).get(obj.field)
        return found

    def _enum_variant(self, ty: T.EnumType, expr: A.FieldAccess) -> T.Type:
        """`Enum.Variant`: a constant of type `ty` whose value is the
        variant's index (spec 77)."""
        idx = self._variant_index(ty, expr.field, expr.line, expr.col)
        if ty.payloads[idx]:
            args = ", ".join("..." for _ in ty.payloads[idx])
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(expr.field),
                f"variant `{ty.name}.{expr.field}` carries {len(ty.payloads[idx])} value(s)",
                help=f"write `{ty.name}.{expr.field}({args})`",
            ))
        if ty.params:
            want = self._type_hints.get(id(expr))
            if not isinstance(want, T.EnumType) or want.template is not ty:
                raise CompileError(Diagnostic(
                    self.filename, expr.line, expr.col, len(expr.field),
                    f"cannot infer type parameter `{ty.params[0]}` of `{ty.name}.{expr.field}`",
                    help="use it where its type is known, such as in an argument, or in a variable "
                         f"declared with a type: `x: {ty}[...] = {ty}.{expr.field}`",
                ))
            ty = want
        if ty.has_data:
            self.result.variant_refs[id(expr)] = (ty, idx)
            return ty
        index = A.IntLit(idx, expr.line, expr.col)
        self.result.expr_types[id(index)] = T.INT
        self.result.const_refs[id(expr)] = A.ConstDef(
            f"{ty.name}.{expr.field}", A.TypeName("int", expr.line, expr.col),
            index, expr.line, expr.col,
        )
        return ty

    def _variant_index(self, ty: T.EnumType, name: str, line: int, col: int) -> int:
        if name not in ty.variants:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(name),
                f"enum {ty.name} has no variant `{name}`",
                help=did_you_mean(name, ty.variants),
            ))
        return ty.variants.index(name)

    def _check_variant_call(self, fn: A.FuncDef, call_id: int, ty: T.EnumType, name: str,
                            args: List[A.Expr], line: int, col: int,
                            locals_: Dict[str, T.Type]) -> T.Type:
        """`Enum.Variant(args)` builds a value (spec 87)."""
        idx = self._variant_index(ty, name, line, col)
        want = ty.payloads[idx]
        shown = f"{ty.name}.{name}"
        if not want:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(name),
                f"variant `{shown}` carries no value", help=f"write `{shown}` without parentheses",
            ))
        self._reject_keywords(args, shown)
        if len(args) != len(want):
            raise CompileError(Diagnostic(
                self.filename, line, col, len(name),
                f"`{shown}` takes {len(want)} argument(s), got {len(args)}",
            ))
        if ty.params:
            made = self._infer_user_type(fn, ty, want, args, shown, call_id, line, col, locals_)
            self.result.variant_refs[call_id] = (made, idx)
            return made
        for i, (arg, wt) in enumerate(zip(args, want, strict=True), start=1):
            at = self._check_expr_expect(fn, arg, locals_, wt)
            if at != wt:
                raise CompileError(Diagnostic(
                    self.filename, line, col, len(name),
                    f"argument {i} of `{shown}`: expected `{wt}`, found `{at}`",
                    help=conversion_hint(wt, at),
                ))
        self.result.variant_refs[call_id] = (ty, idx)
        return ty

    def _pattern_of(self, p: object) -> _Pat:
        """A checked pattern in the form `_missing_case` takes."""
        if isinstance(p, A.TuplePattern):
            return ("tuple", [self._pattern_of(e) for e in p.elems])
        if isinstance(p, A.Name):
            return ("any",)   # `_` or a binding
        if isinstance(p, A.CtorPattern):
            key = p.ctor if isinstance(p.ctor, str) else self.result.variant_refs[id(p)][1]
            return ("ctor", key, [self._pattern_of(a) for a in p.args])
        ref = self.result.variant_refs.get(id(p))
        if ref is not None:
            return ("ctor", ref[1], [])
        return ("lit", self._pattern_key(p))  # type: ignore[arg-type]

    def _pattern_key(self, p: A.Expr) -> object:
        """The value a literal or enum-variant pattern matches."""
        cdef = self.result.const_refs.get(id(p))
        if cdef is not None:
            return cdef.value.value  # type: ignore[union-attr]
        return p.value  # type: ignore[union-attr]

    def _field_of(self, obj_ty: T.Type, field: str, line: int, col: int) -> Tuple[T.ClassType, T.Type]:
        """Look up `field` on a record type, or raise a diagnostic."""
        if isinstance(obj_ty, T.TypeVar):
            raise CompileError(Diagnostic(
                self.filename, line, col, len(field), f"nothing says that `{obj_ty}` has a `{field}`",
                help=did_you_mean(field, [*self.methods_of(obj_ty)]),
            ))
        if not isinstance(obj_ty, T.ClassType):
            raise CompileError(Diagnostic(
                self.filename, line, col, len(field),
                f"`{obj_ty}` has no fields",
            ))
        idx = obj_ty.field_index(field)
        if idx is None:
            raise CompileError(Diagnostic(
                self.filename, line, col, len(field),
                f"{obj_ty} has no field `{field}`",
                help=did_you_mean(field, [f for f, _ in obj_ty.fields]),
            ))
        return obj_ty, obj_ty.fields[idx][1]

    def _check_value_match(self, fn: A.FuncDef, stmt: A.ValueMatch,
                           locals_: Dict[str, T.Type], ret_ty: T.Type) -> bool:
        """match on an int / string / bool with literal, `_`, and binding
        patterns (spec 38). Returns whether every path returns."""
        tt = self._check_expr(fn, stmt.target, locals_)
        if (not T.is_integer(tt) and tt not in (T.STRING, T.BOOL)
                and not isinstance(tt, (T.TupleType, T.EnumType, T.OptionType, T.ResultType))):
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, 5,
                f"cannot match on a `{tt}`",
                help="match works on an integer, string, bool, enum, tuple, Option, or Result",
            ))
        seen: set = set()
        catch_all = False
        all_return = True
        for arm in stmt.arms:
            if catch_all and stmt.header != "match":
                raise CompileError(Diagnostic(
                    self.filename, stmt.arms[0].line, stmt.arms[0].col, 4,
                    f"the pattern of this `{stmt.header} case` always matches",
                    help="assign the value to a name instead",
                ))
            if catch_all:
                raise CompileError(Diagnostic(self.filename, arm.line, arm.col, 4,
                                              "unreachable case after a catch-all pattern"))
            if arm.patterns and isinstance(tt, T.EnumType) and tt.has_data:
                # `Enum.Unit` is not a plain integer here: test its tag.
                arm.tuple_pats, arm.patterns = [*arm.patterns], []
            if arm.tuple_pats:
                binds: Dict[str, T.Type] = {}
                for tp in arm.tuple_pats:
                    alt_binds: Dict[str, T.Type] = {}
                    if self._check_pattern(fn, tp, tt, alt_binds, locals_):
                        catch_all = True
                    if alt_binds and len(arm.tuple_pats) > 1:
                        raise CompileError(Diagnostic(
                            self.filename, arm.line, arm.col, 4,
                            "patterns joined by `|` cannot bind names",
                            help="use `_` in place of the name, or give each pattern its own `case`",
                        ))
                    binds.update(alt_binds)
                arm_locals = dict(locals_)
                arm_locals.update(binds)
                all_return = self._check_block(fn, arm.body, arm_locals, ret_ty) and all_return
                continue
            for p in arm.patterns:
                pt = self._check_expr_expect(fn, p, locals_, tt)
                if pt != tt:
                    raise CompileError(Diagnostic(
                        self.filename, arm.line, arm.col, 4,
                        f"pattern of type `{pt}` cannot match a `{tt}`",
                    ))
                key = self._pattern_key(p)
                if key in seen:
                    raise CompileError(Diagnostic(self.filename, arm.line, arm.col, 4,
                                                  f"duplicate pattern {_show(tt, key)}"))
                seen.add(key)
            arm_locals = dict(locals_)
            if not arm.patterns:
                catch_all = True
                if arm.bind is not None:
                    if arm.bind in locals_:
                        raise CompileError(Diagnostic(
                            self.filename, arm.line, arm.col, len(arm.bind),
                            f"variable `{arm.bind}` already declared",
                        ))
                    arm_locals[arm.bind] = tt
            all_return = self._check_block(fn, arm.body, arm_locals, ret_ty) and all_return
        rows: List[_Pat] = []
        for arm in stmt.arms:
            if arm.tuple_pats:
                rows.extend(self._pattern_of(tp) for tp in arm.tuple_pats)
            elif arm.patterns:
                rows.extend(("lit", self._pattern_key(p)) for p in arm.patterns)
            else:
                rows.append(("any",))
        missing = _missing_case([[r] for r in rows], [tt])
        if missing is not None and stmt.gives_value:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, 5,
                "this match has no value for " + (f"some `{tt}` values" if set(missing[0]) <= set("_(), ")
                                                  else f"`{missing[0]}`"),
                help="add a `case _:` arm, or a `case` for the missing values",
            ))
        if missing is not None and not self._in_stdlib():
            self.result.warnings.append(Diagnostic(
                self.filename, stmt.line, stmt.col, 5,
                f"match does not cover every `{tt}` value" if set(missing[0]) <= set("_(), ")
                else f"match does not cover every value: `{missing[0]}` is not matched",
                severity="warning",
                help="add a `case _:` arm, or a `case` for the missing values",
                code="non-exhaustive-match",
            ))
        return missing is None and all_return

    def _leaves_match_value(self) -> bool:
        """Whether `break` / `continue` here ends an arm of a match expression,
        so that the arm needs no value."""
        return bool(self._match_values) and self._match_values[-1].loops == len(self._loops)

    def _check_match_expr(self, fn: A.FuncDef, expr: A.MatchExpr, locals_: Dict[str, T.Type]) -> T.Type:
        """`x = match e:` (spec 110): each arm gives a value of one type, or
        leaves in another way."""
        sig = self.result.functions[(self.current_module, fn.name)]
        ctx = _MatchValue(len(self._loops), self._type_hints.get(id(expr)))
        errors = len(self._errors)
        self._match_values.append(ctx)
        try:
            ended = self._check_stmt(fn, expr.match, dict(locals_), T.NEVER if sig.never else sig.return_type)
        finally:
            self._match_values.pop()
        if len(self._errors) > errors:
            # Already reported; a message with ERROR_NAME is not shown.
            raise CompileError(Diagnostic(self.filename, expr.line, expr.col, 5, T.ERROR_NAME))
        if not ended:
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, 5, "a case of this match gives no value",
                help="the last line of each `case` must be a value, `return`, `break`, `continue`, "
                     "or a call that does not come back",
            ))
        return ctx.type or T.VOID

    def _check_yield(self, fn: A.FuncDef, stmt: A.Yield, locals_: Dict[str, T.Type]) -> bool:
        ctx = self._match_values[-1]
        ty = (self._check_expr(fn, stmt.value, locals_) if ctx.type is None
              else self._check_expr_expect(fn, stmt.value, locals_, ctx.type))
        if ty is T.VOID:
            return self._never_returns(stmt.value)
        if ctx.type is None:
            ctx.type = ty
        if ty != ctx.type:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, 1,
                f"this case of the match has type `{ty}`, expected `{ctx.type}`",
                help=conversion_hint(ctx.type, ty),
            ))
        return True

    def _check_select(self, fn: A.FuncDef, stmt: A.SelectStmt,
                      locals_: Dict[str, T.Type], ret_ty: T.Type) -> bool:
        """select over channel operations (specs 78 and 103). Exactly one arm
        runs, so it returns when every arm does."""
        all_return = True
        for arm in stmt.arms:
            arm_locals = dict(locals_)
            if arm.chan is not None:
                ct = self._check_expr(fn, arm.chan, locals_)
                if not isinstance(ct, T.ChannelType):
                    raise CompileError(Diagnostic(
                        self.filename, arm.line, arm.col, 4,
                        f"{'chan_recv' if arm.value is None else 'chan_send'} in a select needs a Channel, "
                        f"found `{ct}`",
                    ))
                if arm.value is not None:
                    vt = self._check_expr_expect(fn, arm.value, locals_, ct.elem)
                    if vt != ct.elem:
                        raise CompileError(Diagnostic(
                            self.filename, arm.line, arm.col, 4,
                            f"chan_send argument 2 must be {ct.elem}, found `{vt}`",
                        ))
                if arm.bind is not None:
                    if arm.bind in locals_:
                        raise CompileError(Diagnostic(
                            self.filename, arm.line, arm.col, 4,
                            f"variable `{arm.bind}` already declared",
                        ))
                    arm_locals[arm.bind] = T.option_of(ct.elem)
            elif arm.timeout is not None:
                tt = self._check_expr_expect(fn, arm.timeout, locals_, T.INT)
                if tt is not T.INT:
                    raise CompileError(Diagnostic(
                        self.filename, arm.line, arm.col, 4,
                        f"a select timeout must be int milliseconds, found `{tt}`",
                    ))
            all_return = self._check_block(fn, arm.body, arm_locals, ret_ty) and all_return
        return all_return

    def _check_pattern(self, fn: A.FuncDef, p: Union[A.Expr, A.TuplePattern, A.CtorPattern],
                       ty: T.Type, binds: Dict[str, T.Type], locals_: Dict[str, T.Type]) -> bool:
        """Check `p` against a value of type `ty` and collect its bindings
        into `binds` (specs 74 and 87). Returns whether it matches every
        value."""
        if isinstance(p, A.Name):
            if p.name == "_":
                return True
            if p.name in binds or p.name in locals_:
                raise CompileError(Diagnostic(self.filename, p.line, p.col, len(p.name),
                                              f"variable `{p.name}` already declared"))
            binds[p.name] = ty
            return True
        if isinstance(p, A.TuplePattern):
            if not isinstance(ty, T.TupleType):
                raise CompileError(Diagnostic(self.filename, p.line, p.col, 1,
                                              f"a tuple pattern cannot match a `{ty}`"))
            if len(p.elems) != len(ty.elems):
                raise CompileError(Diagnostic(
                    self.filename, p.line, p.col, 1,
                    f"tuple pattern has {len(p.elems)} elements, but the value is `{ty}`",
                ))
            # A list, not a generator: every element must be checked.
            return all([self._check_pattern(fn, e, et, binds, locals_)
                        for e, et in zip(p.elems, ty.elems, strict=True)])
        if isinstance(p, A.CtorPattern):
            for a, at in zip(p.args, self._ctor_payload(p, ty, locals_), strict=True):
                self._check_pattern(fn, a, at, binds, locals_)
            return False
        pt = self._check_expr_expect(fn, p, locals_, ty)
        if pt != ty:
            raise CompileError(Diagnostic(self.filename, p.line, p.col, 1,
                                          f"pattern of type `{pt}` cannot match a `{ty}`"))
        return False

    def _ctor_payload(self, p: A.CtorPattern, ty: T.Type, locals_: Dict[str, T.Type]) -> List[T.Type]:
        """The types of what constructor pattern `p` takes apart in a `ty`,
        after checking that it can match one."""
        if isinstance(p.ctor, str):
            parts = {"Some": [ty.inner], "None": []} if isinstance(ty, T.OptionType) else (
                {"Ok": [ty.ok], "Err": [ty.err]} if isinstance(ty, T.ResultType) else {})
            if p.ctor not in parts:
                shown = "None" if p.ctor == "None" else f"{p.ctor}(...)"
                raise CompileError(Diagnostic(self.filename, p.line, p.col, len(p.ctor),
                                              f"pattern `{shown}` cannot match a `{ty}`"))
            self.result.variant_refs[id(p)] = (ty, 1 if p.ctor in ("Some", "Ok") else 0)
            return parts[p.ctor]
        name = p.ctor.field
        ety = self._enum_of(p.ctor.obj, locals_)
        if ety is None:
            raise CompileError(Diagnostic(self.filename, p.line, p.col, len(name),
                                          f"`{name}(...)` in a pattern must be a variant of an enum"))
        if isinstance(ty, T.EnumType) and ty.template is ety:
            ety = ty
        idx = self._variant_index(ety, name, p.line, p.col)
        shown = f"{ety.name}.{name}"
        if ety != ty:
            raise CompileError(Diagnostic(self.filename, p.line, p.col, len(name),
                                          f"pattern of type `{ety}` cannot match a `{ty}`"))
        if len(p.args) != len(ety.payloads[idx]):
            raise CompileError(Diagnostic(
                self.filename, p.line, p.col, len(name),
                f"`{shown}` carries {len(ety.payloads[idx])} value(s), but the pattern has {len(p.args)}",
            ))
        self.result.variant_refs[id(p)] = (ety, idx)
        return ety.payloads[idx]

    def _declare_by_assignment(self, fn: A.FuncDef, stmt: A.Assign,
                               locals_: Dict[str, T.Type]) -> bool:
        """`x = e` with `x` not in scope declares `x` with e's type (spec 32)."""
        value = stmt.value
        # A compound assignment (`x += 1`) desugars to `x = x + 1`; it never
        # declares.
        if isinstance(value, A.BinOp) and isinstance(value.left, A.Name) and value.left.name == stmt.name:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, len(stmt.name),
                f"undefined variable: {stmt.name}",
                help=did_you_mean(stmt.name, self._value_names(locals_)),
            ))
        untyped = (
            isinstance(value, (A.NoneExpr, A.OkExpr, A.ErrExpr))
            or (isinstance(value, A.ListLit) and not value.elems)
            or self._is_builtin_call(value, "list_new", locals_)
            or self._is_builtin_call(value, "dict_new", locals_)
            or (isinstance(value, A.DictLit) and not value.keys)
        )
        if untyped:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, len(stmt.name),
                f"cannot infer the type of `{stmt.name}`; declare it as `{stmt.name}: T = ...`",
            ))
        ty = self._check_expr(fn, value, locals_)
        if ty is T.VOID:
            raise CompileError(Diagnostic(
                self.filename, stmt.line, stmt.col, len(stmt.name),
                f"cannot assign a void value to `{stmt.name}`",
            ))
        locals_[stmt.name] = ty
        self.result.local_types[(self.current_module, fn.name, stmt.name)] = ty
        self.result.decl_types[id(stmt)] = ty
        self._note_decl(stmt.name, stmt.line, stmt.col)
        return False

    def _check_dict_builtin(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """dict_new / dict_get / dict_has / dict_remove / dict_keys / dict_values
        (spec 31)."""
        name = call.callee
        arity = {"dict_new": 0, "dict_keys": 1, "dict_values": 1}.get(name, 2)
        if len(call.args) != arity:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(name),
                f"{name} takes {arity} argument{'s' if arity != 1 else ''}, got {len(call.args)}",
            ))
        if name == "dict_new":
            hint = self._type_hints.get(id(call))
            if not isinstance(hint, T.DictType):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(name),
                    "cannot infer the type of dict_new(); give the variable a Dict type",
                ))
            return hint
        dt = self._check_expr(fn, call.args[0], locals_)
        if not isinstance(dt, T.DictType):
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(name),
                f"{name} argument 1 must be a Dict, found `{dt}`",
            ))
        if name == "dict_keys":
            return T.list_of(dt.key)
        if name == "dict_values":
            return T.list_of(dt.value)
        kt = self._check_expr_expect(fn, call.args[1], locals_, dt.key)
        if kt != dt.key:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(name),
                f"{name} argument 2 must be {dt.key}, found `{kt}`",
            ))
        return T.option_of(dt.value) if name == "dict_get" else T.BOOL

    def _check_chan_builtin(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """chan_new / chan_send / chan_recv / chan_close (spec 44)."""
        name = call.callee
        arity = {"chan_new": 1, "chan_send": 2, "chan_recv": 1, "chan_close": 1}[name]
        if len(call.args) != arity:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(name),
                f"{name} takes {arity} argument{'s' if arity != 1 else ''}, got {len(call.args)}",
            ))
        if name == "chan_new":
            if self._check_expr(fn, call.args[0], locals_) is not T.INT:
                raise CompileError(Diagnostic(self.filename, call.line, call.col, len(name),
                                              "chan_new capacity must be int"))
            hint = self._type_hints.get(id(call))
            if not isinstance(hint, T.ChannelType):
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(name),
                    "cannot infer the type of chan_new(); give the variable a Channel type",
                ))
            return hint
        ct = self._check_expr(fn, call.args[0], locals_)
        if not isinstance(ct, T.ChannelType):
            raise CompileError(Diagnostic(self.filename, call.line, call.col, len(name),
                                          f"{name} argument 1 must be a Channel, found `{ct}`"))
        if name == "chan_send":
            vt = self._check_expr_expect(fn, call.args[1], locals_, ct.elem)
            if vt != ct.elem:
                raise CompileError(Diagnostic(self.filename, call.line, call.col, len(name),
                                              f"chan_send argument 2 must be {ct.elem}, found `{vt}`"))
            return T.VOID
        if name == "chan_recv":
            return T.option_of(ct.elem)
        return T.VOID

    def _check_format(self, fn: A.FuncDef, expr: A.FormatExpr, locals_: Dict[str, T.Type]) -> T.Type:
        """`{x:spec}` (spec 92): the parts of the spec must fit the type."""
        t = self._check_expr(fn, expr.value, locals_)
        spec = expr.spec

        def fail(message: str) -> CompileError:
            return CompileError(Diagnostic(self.filename, expr.line, expr.col, 1, message))

        bad = T.not_printable(t)
        if bad is not None:
            raise fail(f"cannot format `{t}`" + _because(t, bad))
        kinds = "dxXob" if T.is_integer(t) else "fe" if t is T.FLOAT else ""
        if spec.type and spec.type not in kinds:
            raise fail(f"format type `{spec.type}` does not apply to `{t}`")
        if spec.precision is not None and not (t is T.FLOAT and spec.type):
            raise fail("a precision needs format type `f` or `e`" if t is T.FLOAT
                       else f"a precision does not apply to `{t}`")
        if not kinds and (spec.zero or spec.plus):
            raise fail(f"`{'0' if spec.zero else '+'}` in a format spec does not apply to `{t}`")
        return T.STRING

    def _never_returns(self, expr: A.Expr) -> bool:
        """Whether the checked expression is a call that does not come back
        (spec 95): `panic`, `os_exit`, or a function declared `-> Never`."""
        if not isinstance(expr, (A.Call, A.CallValue)):
            return False
        r = self.result
        key = r.method_calls.get(id(expr)) or r.call_resolution.get(id(expr))
        if key is not None:
            return r.functions[key].never
        return (isinstance(expr, A.Call) and expr.module is None and expr.callee in ("panic", "os_exit")
                and id(expr) not in r.local_fn_calls)

    def _is_builtin(self, name: str) -> bool:
        return name in BUILTIN_FUNCS and not (
            name in _SHADOWABLE
            and ((self.current_module, name) in self.result.functions or name in self._from_env))

    def _check_ptr_memory(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """The builtins that read, write, and make C pointers (spec 129)."""
        name = call.callee
        self._reject_keywords(call.args, name)

        def fail(message: str, help: Optional[str] = None) -> CompileError:
            return CompileError(Diagnostic(self.filename, call.line, call.col, len(name), message, help=help))

        want = _PTR_MEMORY[name]
        if len(call.args) != want:
            raise fail(f"{name} takes {want} argument{'s' if want != 1 else ''}, got {len(call.args)}")
        hint = self._type_hints.get(id(call))
        if name == "ptr_from_addr":
            at = self._check_expr_expect(fn, call.args[0], locals_, T.U64)
            if at != T.U64:
                raise fail(f"ptr_from_addr argument must be `u64` (usize), found `{at}`")
            return hint if isinstance(hint, T.PtrType) else T.PtrType(T.VOID)
        if name == "ptr_new":
            elem = (self._check_expr_expect(fn, call.args[0], locals_, hint.elem) if isinstance(hint, T.PtrType)
                    else self._check_expr(fn, call.args[0], locals_))
            if not _ffi_type(elem):
                raise fail(f"ptr_new cannot hold a `{elem}`: only integers, float, bool, and ptr[T] can be in C memory")
            return T.PtrType(elem)
        ptr = self._check_expr(fn, call.args[0], locals_)
        if not isinstance(ptr, T.PtrType):
            raise fail(f"{name} {'first ' if want == 2 else ''}argument must be a ptr, found `{ptr}`")
        if name == "ptr_addr":
            return T.U64
        if name == "ptr_cast":
            if not isinstance(hint, T.PtrType):
                raise fail("ptr_cast needs to know the type to convert to",
                           "give the variable a type: `p: ptr[u32] = ptr_cast(q)`")
            return hint
        # The others use the size of what it points to.
        if not _ffi_type(ptr.elem):
            raise fail(f"{name} cannot be used on a `{ptr}`: only integers, float, bool, and ptr[T] can be in C memory",
                       "convert it first: `p: ptr[u8] = ptr_cast(q)`")
        if name.startswith("ptr_load"):
            return ptr.elem
        second = T.INT if name == "ptr_add" else ptr.elem
        at = self._check_expr_expect(fn, call.args[1], locals_, second)
        if at != second:
            raise fail(f"{name} second argument must be `{second}`, found `{at}`")
        return ptr if name == "ptr_add" else T.VOID

    def _check_pairing(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """enumerate(xs), zip(xs, ys, ...) and dict_items(d): lists of tuples
        (spec 91)."""
        name = call.callee
        self._reject_keywords(call.args, name)

        def fail(message: str) -> CompileError:
            return CompileError(Diagnostic(self.filename, call.line, call.col, len(name), message))

        if name == "zip" and len(call.args) < 2:
            raise fail(f"zip takes at least 2 arguments, got {len(call.args)}")
        if name != "zip" and len(call.args) != 1:
            raise fail(f"{name} takes 1 argument, got {len(call.args)}")
        types = [self._check_expr(fn, a, locals_) for a in call.args]
        if name == "dict_items":
            dt = types[0]
            if not isinstance(dt, T.DictType):
                raise fail(f"dict_items argument must be a Dict, found `{dt}`")
            return T.list_of(T.TupleType([dt.key, dt.value]))
        elems: List[T.Type] = [T.INT] if name == "enumerate" else []
        for i, t in enumerate(types, start=1):
            if t is T.STRING or t is T.BYTES:
                elems.append(T.STRING if t is T.STRING else T.U8)
            elif isinstance(t, T.ListType):
                elems.append(t.elem)
            else:
                raise fail(f"{name} argument {i} must be a List, a string or Bytes, found `{t}`")
        return T.list_of(T.TupleType(elems))

    def _check_payload_builtin(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """unwrap(x), expect(x, msg), unwrap_or(x, default) and map_err(r, f)
        (spec 96)."""
        name = call.callee
        self._reject_keywords(call.args, name)

        def fail(message: str) -> CompileError:
            return CompileError(Diagnostic(self.filename, call.line, call.col, len(name), message))

        arity = 1 if name == "unwrap" else 2
        if len(call.args) != arity:
            raise fail(f"{name} takes {arity} argument{'s' if arity > 1 else ''}, got {len(call.args)}")
        t = self._check_expr(fn, call.args[0], locals_)
        if name == "map_err":
            if not isinstance(t, T.ResultType):
                raise fail(f"map_err argument 1 must be a Result, found `{t}`")
            return T.ResultType(t.ok, self._check_err_mapper(fn, call, t.err, locals_))
        if not isinstance(t, (T.OptionType, T.ResultType)):
            raise fail(f"{name} argument 1 must be an Option or a Result, found `{t}`")
        value = t.inner if isinstance(t, T.OptionType) else t.ok
        if arity == 2:
            want = T.STRING if name == "expect" else value
            got = self._check_expr_expect(fn, call.args[1], locals_, want)
            if got != want:
                raise fail(f"{name} argument 2 must be {want}, found `{got}`")
        return value

    def _check_err_mapper(self, fn: A.FuncDef, call: A.Call, err: T.Type, locals_: Dict[str, T.Type]) -> T.Type:
        """The type that the second argument of map_err returns for an `err`."""
        f = call.args[1]
        if isinstance(f, A.Lambda) and len(f.params) == 1:
            # Nothing states what the lambda returns, so look at its body first.
            ret = self._check_expr(fn, f.body, {**locals_, f.params[0]: err})
            self._type_hints[id(f)] = T.FunctionType([err], ret)
        ft = self._check_expr(fn, f, locals_)
        if not isinstance(ft, T.FunctionType) or ft.params != [err] or ft.ret is T.VOID:
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                f"map_err argument 2 must be a function that takes `{err}` and returns a value, found `{ft}`",
            ))
        return ft.ret

    def _require_hashable(self, key: T.Type, line: int, col: int, width: int) -> None:
        bad = T.not_hashable(key)
        if bad is not None:
            raise CompileError(Diagnostic(
                self.filename, line, col, width,
                "Dict keys must be integers, bool, string, enums or tuples of them, "
                f"found `{key}`" + _because(key, bad),
            ))

    def _check_dict_key(self, fn: A.FuncDef, dt: T.DictType, key: A.Expr,
                        locals_: Dict[str, T.Type], line: int, col: int) -> None:
        kt = self._check_expr_expect(fn, key, locals_, dt.key)
        if kt != dt.key:
            raise CompileError(Diagnostic(self.filename, line, col, 1,
                                          f"{dt} key must be {dt.key}, found `{kt}`"))

    def _check_variant(self, fn: A.FuncDef, expr: A.Expr, locals_: Dict[str, T.Type]) -> T.Type:
        """`Some(x)` / `None` / `Ok(x)` / `Err(e)` (spec 30). The expected type,
        if any, fixes the payload types; otherwise the argument does, and an
        undetermined part defaults to int."""
        hint = self._type_hints.get(id(expr))
        if isinstance(expr, A.NoneExpr):
            return hint if isinstance(hint, T.OptionType) else T.OPTION_INT
        assert isinstance(expr, (A.SomeExpr, A.OkExpr, A.ErrExpr))
        if isinstance(expr, A.SomeExpr):
            name, want = "Some", hint.inner if isinstance(hint, T.OptionType) else None
        elif isinstance(expr, A.OkExpr):
            name, want = "Ok", hint.ok if isinstance(hint, T.ResultType) else None
        else:
            name, want = "Err", hint.err if isinstance(hint, T.ResultType) else None
        at = (self._check_expr_expect(fn, expr.arg, locals_, want) if want is not None
              else self._check_expr(fn, expr.arg, locals_))
        if at is T.VOID:
            raise CompileError(Diagnostic(self.filename, expr.line, expr.col, len(name),
                                          f"{name} argument cannot be void"))
        if want is not None and at != want:
            raise CompileError(Diagnostic(
                self.filename, expr.line, expr.col, len(name),
                f"{name} argument must be {want}, found `{at}`",
            ))
        if isinstance(expr, A.SomeExpr):
            return T.option_of(at)
        if isinstance(hint, T.ResultType):
            return hint
        return T.result_of(at, T.INT) if isinstance(expr, A.OkExpr) else T.result_of(T.INT, at)

    def _check_method_call(self, fn: A.FuncDef, call_id: int, recv: T.Type, name: str,
                           args: List[A.Expr], line: int, col: int,
                           locals_: Dict[str, T.Type]) -> T.Type:
        """Check `recv.name(args)` against the method's parameters after
        `self` (spec 33)."""
        key, sig = self._member(recv, name, line, col)
        self.result.method_calls[call_id] = key
        args[:] = self._bind_args(args, sig.node.params[1:], name, line, col)
        if isinstance(recv, T.ClassType) and recv.template is not None:
            args[:] = [replace(a, type=T.substitute(a.type, recv.binding)) if isinstance(a, A.ConstValue) else a
                       for a in args]
        # In a generic function, `recv` is a type parameter and `sig` the trait's.
        ftype = T.substitute(T.FunctionType([pt for _, pt in sig.params[1:]], sig.return_type), {"Self": recv})
        return self._check_fn_value_call(fn, ftype, args, name, line, col, locals_)

    def _static_method(self, cls: T.ClassType, name: str, line: int, col: int) -> FuncKey:
        """The static method `cls.name` (spec 98)."""
        key = cls.statics.get(name)
        if key is None:
            is_method = name in cls.methods
            raise CompileError(Diagnostic(
                self.filename, line, col, len(name),
                f"`{name}` is a method of {cls} and needs a record: `x.{name}(...)`" if is_method
                else f"{cls} has no static method `{name}`",
                help=None if is_method else did_you_mean(name, [*cls.statics]),
            ))
        return key

    def _check_static_call(self, fn: A.FuncDef, call_id: int, cls: T.ClassType, name: str,
                           args: List[A.Expr], line: int, col: int,
                           locals_: Dict[str, T.Type]) -> T.Type:
        key = self._static_method(cls, name, line, col)
        node = self.result.functions[key].node
        args[:] = self._bind_args(args, node.params, name, line, col)
        if cls.params:
            sig = self.result.functions[key]
            if len(args) != len(sig.params):
                raise CompileError(Diagnostic(
                    self.filename, line, col, len(name),
                    f"{name} takes {len(sig.params)} arguments, got {len(args)}",
                ))
            generic = _Generic([p.name for p in cls.params], [t for _, t in sig.params], sig.return_type,
                               [p.default for p in node.params])
            binding = self._infer_types(fn, generic, args, f"{cls}.{name}", self._type_hints.get(call_id),
                                        line, col, locals_)
            self.result.call_resolution[call_id] = self._instantiate(key, binding, line, col)
            return T.substitute(sig.return_type, binding)
        self.result.call_resolution[call_id] = key
        return self._check_fn_value_call(fn, self._func_value_type(key), args, name, line, col, locals_)

    def _no_member(self, cls: T.ClassType, name: str, line: int, col: int) -> CompileError:
        """The error for a call `x.name(...)` that names nothing of `cls`."""
        if name in cls.statics:
            return CompileError(Diagnostic(
                self.filename, line, col, len(name),
                f"`{name}` is a static method; call it as `{cls}.{name}(...)`",
            ))
        return CompileError(Diagnostic(
            self.filename, line, col, len(name), f"{cls} has no field or method `{name}`",
            help=did_you_mean(name, self._members(cls)),
        ))

    def _func_value_type(self, key: FuncKey) -> T.FunctionType:
        sig = self.result.functions[key]
        return T.FunctionType([pt for _, pt in sig.params], sig.return_type)

    def _check_fn_value_call(
        self,
        fn: A.FuncDef,
        callee_ty: T.Type,
        args: List[A.Expr],
        what: str,
        line: int,
        col: int,
        locals_: Dict[str, T.Type],
    ) -> T.Type:
        """Type-check a call through a function value of type callee_ty."""
        if not isinstance(callee_ty, T.FunctionType):
            raise CompileError(Diagnostic(
                self.filename, line, col, max(1, len(what)),
                f"`{callee_ty}` is not callable",
            ))
        self._reject_keywords(args, what)
        if len(args) != len(callee_ty.params):
            raise CompileError(Diagnostic(
                self.filename, line, col, max(1, len(what)),
                f"`{what}` expects {len(callee_ty.params)} argument(s), got {len(args)}",
            ))
        for i, (arg, pty) in enumerate(zip(args, callee_ty.params, strict=True), start=1):
            at = self._check_expr_expect(fn, arg, locals_, pty)
            if at != pty:
                raise CompileError(Diagnostic(
                    self.filename, line, col, max(1, len(what)),
                    f"argument {i} of `{what}`: expected `{pty}`, found `{at}`",
                    help=conversion_hint(pty, at),
                ))
        return callee_ty.ret

    def _check_user_call(self, fn: A.FuncDef, call: A.Call, locals_: Dict[str, T.Type]) -> T.Type:
        """Resolve and type-check a call to a user-defined function (qualified
        or not). Builtins must already have been dispatched."""
        key = self._resolve_user_func(call)
        sig = self.result.functions[key]
        call.args = self._bind_args(call.args, sig.node.params, call.callee, call.line, call.col)
        if len(call.args) != len(sig.params):
            raise CompileError(Diagnostic(
                self.filename, call.line, call.col, len(call.callee),
                f"`{call.callee}` expects {len(sig.params)} argument(s), got {len(call.args)}",
                labels=[self._label(sig.module, sig.node, 3, "defined here")],
            ))
        if key in self._generics:
            return self._check_generic_call(fn, call, key, sig, locals_)
        for i, (arg, (pname, pty)) in enumerate(zip(call.args, sig.params)):
            at = self._check_expr_expect(fn, arg, locals_, pty)
            if at != pty:
                raise CompileError(Diagnostic(
                    self.filename, call.line, call.col, len(call.callee),
                    f"argument {i + 1} of `{call.callee}`: expected `{pty}`, found `{at}`",
                    help=conversion_hint(pty, at),
                    labels=[self._label(sig.module, sig.node.params[i], len(pname), f"`{pname}` is declared here")],
                ))
        return sig.return_type


def _definitions(mod: A.Module) -> List[Any]:
    """Everything in `mod` that has a name in its namespace."""
    return [*mod.functions, *mod.type_aliases, *mod.classes, *mod.constants, *mod.enums, *mod.traits]


def analyze(module: A.Module, filename: str = "<input>") -> SemaResult:
    """Analyze a single module (no imports). Convenience wrapper used by tests."""
    program = LoadedProgram(root=module, root_name="<root>")
    return Sema(program, filename).analyze()


def analyze_program(program: LoadedProgram, filename: str = "<input>", require_main: bool = True,
                    cell: Optional[Cell] = None,
                    checked_before: Optional[Mapping[Optional[str], List[Diagnostic]]] = None) -> SemaResult:
    with deep_recursion(lambda: too_deep(filename)), program.locating_errors():
        result = Sema(program, filename, require_main, cell, checked_before).analyze()
    result.warnings = [program.relocate(w) for w in result.warnings]
    return result
