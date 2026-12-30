"""Evaluation of checked constant expressions (spec 97).

Values are plain Python values: int, float, bool, str and bytes for the scalar
types; a tuple for a List and for a tuple; `()` / `(x,)` for None / Some;
`(True, x)` / `(False, e)` for Ok / Err; and `(index, values)` for an enum, or
just the index when no variant of the enum carries values.
"""

from __future__ import annotations

import math
import operator
from typing import Any, Callable

from . import ast_nodes as A
from . import types as T


class ConstError(Exception):
    """The expression cannot be computed; `node` is the part to blame."""

    def __init__(self, message: str, node: A.Expr) -> None:
        super().__init__(message)
        self.message = message
        self.node = node


_COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
    ">": operator.gt, ">=": operator.ge,
}
_PLAIN: dict[str, Callable[[Any, Any], Any]] = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "&": operator.and_, "|": operator.or_, "^": operator.xor,
}


def _int_op(node: A.BinOp, ty: T.IntType, l: int, r: int) -> int:
    op = node.op
    if op in ("<<", ">>"):
        if not 0 <= r < ty.bits:
            raise ConstError(f"shift count {r} is out of range for `{ty}`", node)
        if op == ">>":
            return l >> r
        bits = (l << r) & ((1 << ty.bits) - 1)   # drops the high bits, as at run time
        return bits - (1 << ty.bits) if bits > ty.max else bits
    if op in ("/", "%"):
        if r == 0:
            raise ConstError("division by zero in a constant expression", node)
        q = abs(l) // abs(r) * (1 if (l < 0) == (r < 0) else -1)   # towards zero
        v = q if op == "/" else l - q * r
    else:
        v = _PLAIN[op](l, r)
    return _in_range(node, op, ty, v)


def _in_range(node: A.Expr, op: str, ty: T.IntType, v: int) -> int:
    if not ty.min <= v <= ty.max:
        raise ConstError(f"`{op}` overflows `{ty}` in a constant expression", node)
    return v


def _float_op(op: str, l: float, r: float) -> float:
    """IEEE 754 arithmetic; Python raises where the hardware gives inf or nan."""
    if op == "/" and r == 0:
        return math.nan if l == 0 or math.isnan(l) else math.copysign(math.inf, l) * math.copysign(1, r)
    if op == "%":
        return math.nan if r == 0 or math.isinf(l) else math.fmod(l, r)
    return l / r if op == "/" else float(_PLAIN[op](l, r))


def evaluate(node: A.Expr, type_of: Callable[[A.Expr], T.Type], ref: Callable[[A.Expr], Any]) -> Any:
    """The value of `node`. `ref` gives the value of a name, a variant, or a
    variant with arguments left out, and raises ConstError for others."""
    def ev(e: A.Expr) -> Any:
        if isinstance(e, A.ConstValue):
            return e.value
        if isinstance(e, (A.IntLit, A.FloatLit, A.BoolLit, A.StringLit, A.BytesLit)):
            return e.value
        if isinstance(e, (A.ListLit, A.TupleLit)):
            return tuple(ev(x) for x in e.elems)
        if isinstance(e, A.NoneExpr):
            return ()
        if isinstance(e, A.SomeExpr):
            return (ev(e.arg),)
        if isinstance(e, (A.OkExpr, A.ErrExpr)):
            return (isinstance(e, A.OkExpr), ev(e.arg))
        if isinstance(e, A.IfExpr):
            return ev(e.then) if ev(e.cond) else ev(e.els)
        if isinstance(e, A.UnaryOp):
            v = ev(e.operand)
            if e.op == "not":
                return not v
            ty = type_of(e)
            if not isinstance(ty, T.IntType):
                return -v
            if e.op == "~":
                return ~v if ty.signed else ty.max - v
            return _in_range(e, "-", ty, -v)
        if isinstance(e, A.BinOp):
            return binary(e)
        if isinstance(e, (A.Call, A.CallValue)):
            return (ref(e), tuple(ev(x) for x in e.args))
        return ref(e)

    def binary(e: A.BinOp) -> Any:
        l = ev(e.left)
        if e.op in ("and", "or"):
            return l if l == (e.op == "or") else ev(e.right)
        r = ev(e.right)
        if e.op in ("in", "not in"):
            found = l in r if isinstance(r, (str, bytes)) else any(l == x for x in r)
            return found == (e.op == "in")
        if e.op in _COMPARE:
            return _COMPARE[e.op](l, r)
        ty = type_of(e)
        if isinstance(ty, T.IntType):
            return _int_op(e, ty, l, r)
        if ty is T.FLOAT:
            return _float_op(e.op, l, r)
        return l + r   # string and Bytes

    return ev(node)
