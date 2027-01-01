"""AST node definitions for rw.

Type annotations in source (e.g. `int`, `Future[int]`, `string`, `void`)
are represented by `TypeExpr` nodes here; they are resolved to concrete
`types.Type` objects in Sema.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional, Union


# ----- Type expressions (as written in source) -----

@dataclass
class TypeName:
    name: str          # "int", "float", "bool", "string", "void"
    line: int
    col: int
    # Module qualifier for `mod.Class` type names (spec 20). None otherwise.
    module: Optional[str] = None
    # `Name[A, B]` for a generic class or enum (spec 115).
    args: List["TypeExpr"] = field(default_factory=list)


@dataclass
class TypeFuture:
    inner: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeCallable:
    """`Callable[[P1, ..., Pn], R]` (spec 21)."""
    params: List["TypeExpr"]
    ret: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeList:
    """`List[T]` for a non-int element type (spec 22). `List[int]` stays a
    `TypeName("List[int]")`."""
    elem: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeOption:
    """`Option[T]` for a non-int T (spec 30)."""
    inner: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeResult:
    """`Result[T, E]` other than `Result[int, int]` (spec 30)."""
    ok: "TypeExpr"
    err: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeDict:
    """`Dict[K, V]` (spec 31)."""
    key: "TypeExpr"
    value: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeChannel:
    """`Channel[T]` (spec 44)."""
    elem: "TypeExpr"
    line: int
    col: int


@dataclass
class TypeTuple:
    """`tuple[T1, ..., Tn]` (spec 37)."""
    elems: List["TypeExpr"]
    line: int
    col: int


@dataclass
class TypePtr:
    """`ptr[T]`: an opaque C pointer (spec 81)."""
    elem: "TypeExpr"
    line: int
    col: int


TypeExpr = Union[TypeName, TypeFuture, TypeCallable, TypeList, TypeOption, TypeResult, TypeDict,
                 TypeTuple, TypeChannel, TypePtr]


# ----- Expressions -----

@dataclass
class IntLit:
    value: int
    line: int
    col: int


@dataclass
class FloatLit:
    value: float
    line: int
    col: int


@dataclass
class BoolLit:
    value: bool
    line: int
    col: int


@dataclass
class BytesLit:
    """`b"..."` (spec 94)."""
    value: bytes
    line: int
    col: int


@dataclass
class StringLit:
    value: str
    line: int
    col: int


@dataclass
class Name:
    name: str
    line: int
    col: int


@dataclass
class UnaryOp:
    op: str            # "-", "not"
    operand: "Expr"
    line: int
    col: int


@dataclass
class BinOp:
    op: str            # "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "and", "or"
    left: "Expr"
    right: "Expr"
    line: int
    col: int


@dataclass
class Lambda:
    # `lambda a, b: expr` (spec 71): parameter types come from the expected
    # Callable type.
    params: List[str]
    body: "Expr"
    line: int
    col: int


@dataclass
class IfExpr:
    # Conditional expression: `then if cond else els` (Python ternary syntax).
    then: "Expr"
    cond: "Expr"
    els: "Expr"
    line: int
    col: int


@dataclass
class Call:
    callee: str        # MVP: simple identifier only
    args: List["Expr"]
    line: int
    col: int
    # Module qualifier for `mod.func(...)` calls. None for unqualified calls
    # (the common case: local functions and builtins). See spec 17.
    module: Optional[str] = None


@dataclass
class SpawnExpr:
    call: "Union[Call, CallValue]"  # spawn target must be a call
    line: int
    col: int


@dataclass
class AwaitExpr:
    target: "Expr"
    line: int
    col: int


@dataclass
class TryExpr:
    """`expr?`: unwrap an Option / Result or return its None / Err (spec 79)."""
    target: "Expr"
    line: int
    col: int


@dataclass
class SomeExpr:
    arg: "Expr"
    line: int
    col: int


@dataclass
class NoneExpr:
    line: int
    col: int


@dataclass
class OkExpr:
    arg: "Expr"
    line: int
    col: int


@dataclass
class ErrExpr:
    arg: "Expr"
    line: int
    col: int


@dataclass
class ListLit:
    """`[e1, ..., en]` (spec 29). `rest` names the variadic parameter if these
    are the arguments for one (spec 116)."""
    elems: List["Expr"]
    line: int
    col: int
    rest: Optional[str] = None


@dataclass
class RangeExpr:
    """`range(start, stop, step)` as the iterable of a comprehension (spec 102)."""
    start: "Expr"
    stop: "Expr"
    step: "Expr"
    line: int
    col: int


@dataclass
class ListComp:
    """`[elem for names in iterable if cond]` (spec 102). The body of `loop` is
    one CompAppend."""
    elem: "Expr"
    cond: Optional["Expr"]
    loop: "ForEach"
    line: int
    col: int


@dataclass
class KeywordArg:
    """`name=value` in a call's argument list (spec 41). Sema replaces the
    call's arguments with the bound positional list before type checking."""
    name: str
    value: "Expr"
    line: int
    col: int


@dataclass
class StarArg:
    """`*xs` in a call's argument list (spec 116): the list for a variadic
    parameter. Sema replaces it with `xs`, like a KeywordArg."""
    value: "Expr"
    line: int
    col: int


@dataclass
class TupleLit:
    """`(e1, ..., en)` with n >= 2 (spec 37)."""
    elems: List["Expr"]
    line: int
    col: int


@dataclass
class DictLit:
    """`{k1: v1, ..., kn: vn}` (spec 36)."""
    keys: List["Expr"]
    values: List["Expr"]
    line: int
    col: int


@dataclass
class Index:
    """`obj[index]` on a list or a string (spec 29)."""
    obj: "Expr"
    index: "Expr"
    line: int
    col: int


@dataclass
class Slice:
    """`obj[start:stop]` with optional bounds (spec 29)."""
    obj: "Expr"
    start: Optional["Expr"]
    stop: Optional["Expr"]
    line: int
    col: int


@dataclass
class CallValue:
    """A call whose callee is an expression rather than a bare name, e.g.
    `a.b.handler(x)` or `pick()(x)` (spec 21)."""
    callee: "Expr"
    args: List["Expr"]
    line: int
    col: int


@dataclass
class FieldAccess:
    """`obj.field` on a record (spec 20)."""
    obj: "Expr"
    field: str
    line: int
    col: int


@dataclass
class FormatSpec:
    """`[[fill]align][+][0][width][.precision][type]` (spec 92); a part that
    was not written is empty, False, 0 or None."""
    fill: str
    align: str              # "<", ">", "^" or ""
    plus: bool
    zero: bool
    width: int
    precision: Optional[int]
    type: str               # one of "dxXobfe" or ""


@dataclass
class FormatExpr:
    """`{value:spec}` in an f-string (spec 92)."""
    value: "Expr"
    spec: FormatSpec
    line: int               # of the spec
    col: int


@dataclass
class ConstValue:
    """A constant expression that sema has computed: a value of `type` in the
    form described in consteval.py (spec 97). `source` is the expression it
    replaces: sema's tables are keyed by id(), so its nodes must stay alive."""
    value: Any
    type: Any   # types.Type
    source: "Expr"
    line: int
    col: int


Expr = Union[
    IntLit, FloatLit, BoolLit, StringLit, BytesLit, Name,
    UnaryOp, BinOp, IfExpr, "MatchExpr", Call, SpawnExpr, AwaitExpr, TryExpr,
    SomeExpr, NoneExpr,
    OkExpr, ErrExpr,
    FieldAccess, CallValue, ListLit, Index, Slice, DictLit, TupleLit, KeywordArg, StarArg, Lambda, FormatExpr,
    ConstValue, RangeExpr, ListComp,
]


# ----- Statements -----

@dataclass
class VarDecl:
    name: str
    type_expr: TypeExpr
    value: Expr
    line: int
    col: int
    # True for the loop variable a range-for desugars to. Like Python, a loop
    # may reuse a variable that already exists with the same type.
    implicit: bool = False


@dataclass
class Assign:
    name: str
    value: Expr
    line: int
    col: int


@dataclass
class ExprStmt:
    expr: Expr
    line: int
    col: int
    show: bool = False   # print the value; only in `rwc repl` (spec 124)


@dataclass
class Return:
    value: Optional[Expr]
    line: int
    col: int


@dataclass
class If:
    cond: Expr
    then_body: List["Stmt"]
    # elif chains are normalized into nested If's inside else_body.
    else_body: List["Stmt"]
    line: int
    col: int


@dataclass
class While:
    cond: Expr
    body: List["Stmt"]
    line: int
    col: int
    # Statements run after every iteration, including one ended by
    # `continue` (like the third clause of a C `for`). Used by the desugared
    # range-for to advance its variable.
    update: List["Stmt"] = field(default_factory=list)


@dataclass
class Break:
    line: int
    col: int


@dataclass
class Continue:
    line: int
    col: int


@dataclass
class Assert:
    cond: "Expr"
    msg: Optional["Expr"]
    line: int
    col: int


@dataclass
class For:
    var: str               # loop variable name
    start: Expr            # int expr
    stop: Expr             # int expr
    step: Expr             # int expr (defaults filled by parser)
    body: List["Stmt"]
    line: int
    col: int


@dataclass
class ForEach:
    """`for x in iterable:` (spec 29); several names unpack each element,
    which is a tuple (spec 91)."""
    names: List[str]
    iterable: Expr
    body: List["Stmt"]
    line: int
    col: int


@dataclass
class CompAppend:
    """Append `elem` to the list the innermost comprehension builds, if `cond`
    holds (spec 102). Only the parser makes these."""
    elem: Expr
    cond: Optional[Expr]
    line: int
    col: int


@dataclass
class MatchStmt:
    target: Expr
    style: str                              # "option" or "result"
    # Option-style fields (None when style == "result")
    some_var: Optional[str]
    some_block: Optional[List["Stmt"]]
    none_block: Optional[List["Stmt"]]
    # Result-style fields (None when style == "option")
    ok_var: Optional[str]
    ok_block: Optional[List["Stmt"]]
    err_var: Optional[str]
    err_block: Optional[List["Stmt"]]
    line: int
    col: int


@dataclass
class TuplePattern:
    """`(p1, ..., pn)` in a `case` (spec 74). Each element is an int /
    string / bool literal, a Name (`_` matches anything, any other name
    binds the element), or a nested TuplePattern or CtorPattern."""
    elems: List[Union[Expr, "TuplePattern", "CtorPattern"]]
    line: int
    col: int


@dataclass
class CtorPattern:
    """`Some(p)`, `None`, `Ok(p)`, `Err(p)`, or `Enum.Variant(p1, ...)` in a
    `case` (spec 87). `ctor` is the builtin name, or the FieldAccess naming
    the variant. `args` are patterns, as in a TuplePattern."""
    ctor: Union[str, FieldAccess]
    args: List[Union[Expr, TuplePattern, "CtorPattern"]]
    line: int
    col: int


@dataclass
class MatchArm:
    """One `case` of a ValueMatch. `patterns` are literals joined by `|`;
    when empty the arm is a catch-all, binding the value to `bind` unless
    it is `_` (bind is None), or it has `tuple_pats`: patterns with parts,
    joined by `|` (specs 74 and 87)."""
    patterns: List[Expr]
    bind: Optional[str]
    body: List["Stmt"]
    line: int
    col: int
    tuple_pats: List[Union[Expr, TuplePattern, CtorPattern]] = field(default_factory=list)


@dataclass
class ValueMatch:
    """`match e:` with literal / `_` / binding patterns (spec 38), or
    `if case p = e:` and `while case p = e:` as a match with an arm for `p`
    and a `_` arm; `header` is then the keyword (spec 96)."""
    target: Expr
    arms: List[MatchArm]
    line: int
    col: int
    header: str = "match"
    # The match of a MatchExpr: a missing case is then an error (spec 110).
    gives_value: bool = False


@dataclass
class MatchExpr:
    """`match e:` where a value is expected (spec 110). Every arm ends with a
    Yield, or leaves the match in another way."""
    match: Union[ValueMatch, MatchStmt]
    line: int
    col: int


@dataclass
class Yield:
    """The last line of an arm of a MatchExpr: its value. Not a statement of
    the language."""
    value: "Expr"
    line: int
    col: int


@dataclass
class SelectArm:
    """One `case` of a select (specs 78 and 103): `chan_recv(chan) [as bind]`,
    `chan_send(chan, value)` if value is set, `timeout(ms)` if timeout is set,
    or the default `_`."""
    chan: Optional[Expr]
    bind: Optional[str]
    body: List["Stmt"]
    line: int
    col: int
    value: Optional[Expr] = None
    timeout: Optional[Expr] = None

    @property
    def is_default(self) -> bool:
        return self.chan is None and self.timeout is None


@dataclass
class SelectStmt:
    """`select:` over channel operations (specs 78 and 103)."""
    arms: List[SelectArm]
    line: int
    col: int


@dataclass
class FieldAssign:
    """`obj.field = value` on a record (spec 20)."""
    obj: Expr
    field: str
    value: Expr
    line: int
    col: int


@dataclass
class IndexAssign:
    """`obj[index] = value`; valid only for dicts (spec 31)."""
    obj: Expr
    index: Expr
    value: Expr
    line: int
    col: int


@dataclass
class Defer:
    """`defer <call>`: run the call when the function returns, last deferred
    first (spec 47)."""
    stmt: "ExprStmt"
    line: int
    col: int


@dataclass
class With:
    """`with expr [as name]:` — releases the resource when the body is left
    by any path (spec 47)."""
    expr: Expr
    var: Optional[str]
    body: List["Stmt"]
    line: int
    col: int


@dataclass
class TupleAssign:
    """`a, b = e`: unpack a tuple; `_` discards (spec 37)."""
    names: List[str]
    value: Expr
    line: int
    col: int


@dataclass
class LocalFunc:
    # A `def` inside a function body (spec 71): a closure bound to func.name.
    func: "FuncDef"
    line: int
    col: int


Stmt = Union[
    VarDecl, Assign, ExprStmt, Return, If, While, For, MatchStmt, Break, Continue, Assert,
    FieldAssign, ForEach, IndexAssign, TupleAssign, ValueMatch, SelectStmt, Defer, With, LocalFunc, Yield,
    CompAppend,
]


# ----- Top level -----

@dataclass
class Param:
    name: str
    type_expr: TypeExpr
    line: int
    col: int
    # A literal default value (spec 41); None when the parameter is required.
    default: Optional["Expr"] = None
    # `*name: T` (spec 116): takes the remaining arguments. `type_expr` is List[T].
    variadic: bool = False


@dataclass
class TypeParam:
    name: str
    line: int
    col: int
    bounds: List["TypeName"] = field(default_factory=list)   # `T: A + B` (spec 109)


@dataclass
class FuncDef:
    name: str
    params: List[Param]
    return_type: TypeExpr
    body: List[Stmt]
    line: int
    col: int
    # `extern "c" def ...` (spec 81): the C symbol it names.
    extern_symbol: Optional[str] = None
    # `def f[T, U](...)` (spec 108); empty for an ordinary function. A method
    # has those of its class (spec 115).
    type_params: List[TypeParam] = field(default_factory=list)
    # An extern function with a body, for C to call (spec 130).
    exported: bool = False
    # `extern "asm" def ...` (spec 132): the instructions; the body is empty.
    asm: Optional[List[StringLit]] = None

    @property
    def declared_only(self) -> bool:
        """Whether it is written in C."""
        return self.extern_symbol is not None and not self.exported


@dataclass
class TypeAlias:
    name: str               # the new alias name, e.g. "UserId"
    target: TypeExpr        # the existing type it aliases
    line: int
    col: int


@dataclass
class Import:
    # The name as written, e.g. "math_lib". The loader replaces it with the key
    # of the loaded module, which differs when two modules share a name (spec 106).
    module: str
    # `import x as m` (PR3). None for plain import.
    alias: Optional[str]
    # `from x import y[, z as w]` (PR2). List of (name, alias). None for plain import.
    names: Optional[List["tuple[str, Optional[str]]"]]
    line: int
    col: int
    # `import shapes.geo`: the dependency the module is in (spec 106).
    package: Optional[str] = None
    # The name as written; `module` before the loader replaced it.
    name: str = ""


@dataclass
class FieldDecl:
    name: str
    type_expr: TypeExpr
    line: int
    col: int
    default: Optional[Expr] = None   # a constant expression (spec 98)


@dataclass
class ClassDef:
    """A record type: `class Name:` with typed fields (spec 20) and methods
    (spec 33). Each method is also lowered to a module-level FuncDef named
    `Name.method` whose first parameter is `self: Name`. `statics` are those
    without `self` (spec 98); they are not in `methods`."""
    name: str
    fields: List[FieldDecl]
    line: int
    col: int
    methods: List[str] = field(default_factory=list)
    method_defs: List["FuncDef"] = field(default_factory=list)
    statics: List[str] = field(default_factory=list)
    type_params: List[TypeParam] = field(default_factory=list)   # `class Name[T]` (spec 115)


@dataclass
class EnumDef:
    """`enum Name:` with one variant per line (spec 77). `payloads` has the
    types each variant carries (spec 87), usually none."""
    name: str
    variants: List[str]
    line: int
    col: int
    variant_pos: List["tuple[int, int]"] = field(default_factory=list)
    payloads: List[List[TypeExpr]] = field(default_factory=list)
    type_params: List[TypeParam] = field(default_factory=list)   # `enum Name[T]` (spec 115)


@dataclass
class TraitDef:
    """`trait Name:` (spec 109). Each method is a FuncDef `Name.method` with
    `self: Self`; those in `required` have no body."""
    name: str
    methods: List["FuncDef"]
    required: List[str]
    line: int
    col: int


@dataclass
class ImplDef:
    """`impl Trait for Type:` (spec 109). Its methods are functions of the
    module too; sema names them after the type."""
    trait: TypeName
    type_expr: TypeExpr
    methods: List["FuncDef"]
    line: int
    col: int


@dataclass
class ConstDef:
    """Module-level `NAME: T = expr` (specs 35 and 97). Sema replaces the value
    by a ConstValue."""
    name: str
    type_expr: TypeExpr
    value: Expr
    line: int
    col: int


@dataclass
class Module:
    functions: List[FuncDef] = field(default_factory=list)
    type_aliases: List[TypeAlias] = field(default_factory=list)
    imports: List[Import] = field(default_factory=list)
    classes: List[ClassDef] = field(default_factory=list)
    constants: List[ConstDef] = field(default_factory=list)
    enums: List[EnumDef] = field(default_factory=list)
    traits: List[TraitDef] = field(default_factory=list)
    impls: List[ImplDef] = field(default_factory=list)
    # The names defined with `pub`, and whether only those are visible to other
    # modules (spec 117; the loader decides).
    public: List[str] = field(default_factory=list)
    sealed: bool = False
