"""Concrete types resolved by Sema (distinct from AST TypeExpr)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


class Type:
    name: str

    def __repr__(self) -> str:
        return self.name

    def __str__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Type) and repr(self) == repr(other)

    def __hash__(self) -> int:
        return hash(repr(self))

    def __deepcopy__(self, memo: Dict[int, Any]) -> "Type":
        return self   # types are shared, also by copies of a function body


class _Primitive(Type):
    def __init__(self, name: str) -> None:
        self.name = name


class IntType(_Primitive):
    """An integer type of a fixed width (spec 80). `int` is the 64-bit
    signed one; `i64` / `isize` name the same object, `usize` names `u64`."""

    def __init__(self, name: str, bits: int, signed: bool) -> None:
        super().__init__(name)
        self.bits = bits
        self.signed = signed

    @property
    def min(self) -> int:
        return -(1 << (self.bits - 1)) if self.signed else 0

    @property
    def max(self) -> int:
        return (1 << (self.bits - 1)) - 1 if self.signed else (1 << self.bits) - 1


# The type of a variable whose declaration did not compile (spec 84). Its name
# cannot be written in a program: a diagnostic that mentions it only repeats an
# error that was already reported.
ERROR_NAME = "\0error"
ERROR = _Primitive(ERROR_NAME)

INT = IntType("int", 64, True)
I8 = IntType("i8", 8, True)
I16 = IntType("i16", 16, True)
I32 = IntType("i32", 32, True)
U8 = IntType("u8", 8, False)
U16 = IntType("u16", 16, False)
U32 = IntType("u32", 32, False)
U64 = IntType("u64", 64, False)

# Integer type names, including the aliases (spec 80).
INT_TYPE_NAMES: Dict[str, IntType] = {
    "int": INT, "i64": INT, "isize": INT,
    "i8": I8, "i16": I16, "i32": I32,
    "u8": U8, "u16": U16, "u32": U32, "u64": U64, "usize": U64,
}
FLOAT = _Primitive("float")
BOOL = _Primitive("bool")
STRING = _Primitive("string")
VOID = _Primitive("void")
NEVER = _Primitive("Never")  # only as the return type of a function (spec 95)
BYTES = _Primitive("Bytes")
MUTEX = _Primitive("Mutex")  # a reference to a runtime lock (spec 46)
RWLOCK = _Primitive("RWLock")  # a reference to a runtime reader-writer lock (spec 76)
CONDVAR = _Primitive("CondVar")  # a reference to a runtime condition variable (spec 76)


@dataclass(eq=False)
class FutureType(Type):
    inner: Type

    def __post_init__(self) -> None:
        self.name = f"Future[{self.inner}]"


class _UserType(Type):
    """A type that the program declares with `class` or `enum`, compared by
    identity: two with the same name in different modules are different types.

    `class Stack[T]` (spec 115) declares a template. It has `params` and is not
    the type of any value; `apply` gives those types, such as `Stack[int]`.
    Each is one object, so identity works for them as well."""

    def __init__(self, name: str, module: Optional[str]) -> None:
        # Display name: bare for the entry module, qualified for imports.
        self.name = name if module is None else f"{module}.{name}"
        self.short_name = name
        self.module = module
        self.params: List[TypeVar] = []
        self.template: Optional[Any] = None
        self.args: List[Type] = []
        self._applied: Dict[Any, Any] = {}

    def _apply(self, args: List[Type], new: Any) -> Any:
        # A type parameter is known by its name only, but what it can do
        # depends on where it was declared.
        key = tuple((a, frozenset((v.name, v.bounds) for v in _vars(a))) for a in args)
        if key not in self._applied:
            new.name = f"{self.name}[{', '.join(str(a) for a in args)}]"
            new.template, new.args = self, args
            self._applied[key] = new
        return self._applied[key]

    @property
    def binding(self) -> Dict[str, Type]:
        """The type arguments by the name of their parameter."""
        if self.template is None:
            return {}
        return {p.name: a for p, a in zip(self.template.params, self.args, strict=True)}

    def __eq__(self, other: object) -> bool:
        return self is other

    def __hash__(self) -> int:
        return id(self)


class ClassType(_UserType):
    """A user-declared record type (spec 20). `fields` is filled in after every
    class name of the module is known, so classes may refer to later classes."""

    def __init__(self, name: str, module: Optional[str]) -> None:
        super().__init__(name, module)
        self._fields: List[Tuple[str, Type]] = []
        # Method name -> (module, "Class.method") function key (spec 33).
        self._methods: Dict[str, Tuple[Optional[str], str]] = {}
        # The same for static methods, and field name -> ConstValue (spec 98).
        self.statics: Dict[str, Tuple[Optional[str], str]] = {}
        self.defaults: Dict[str, Any] = {}

    def apply(self, args: List[Type]) -> "ClassType":
        new = ClassType(self.short_name, self.module)
        new.statics = self.statics
        return self._apply(args, new)

    @property
    def fields(self) -> List[Tuple[str, Type]]:
        # Not when the type is made: the template may not have them yet, and
        # they may contain this type again.
        if self.template is not None and len(self._fields) != len(self.template._fields):
            self._fields = [(n, substitute(t, self.binding)) for n, t in self.template._fields]
        return self._fields

    @property
    def methods(self) -> Dict[str, Tuple[Optional[str], str]]:
        if self.template is not None and len(self._methods) != len(self.template._methods):
            types = ", ".join(str(a) for a in self.args)
            self._methods = {n: (m, f"{f}[{types}]") for n, (m, f) in self.template._methods.items()}
        return self._methods

    def field_index(self, name: str) -> Optional[int]:
        for i, (fname, _) in enumerate(self.fields):
            if fname == name:
                return i
        return None


class EnumType(_UserType):
    """A user-declared enum (spec 77): a value is the index of one of
    `variants`, with the values of `payloads[index]` (spec 87). `payloads` is
    filled in after every type name is known."""

    def __init__(self, name: str, module: Optional[str], variants: List[str]) -> None:
        super().__init__(name, module)
        self.variants = variants
        self._payloads: List[List[Type]] = [[] for _ in variants]

    def apply(self, args: List[Type]) -> "EnumType":
        return self._apply(args, EnumType(self.short_name, self.module, self.variants))

    @property
    def payloads(self) -> List[List[Type]]:
        if self.template is not None and [*map(len, self._payloads)] != [*map(len, self.template._payloads)]:
            self._payloads = [[substitute(t, self.binding) for t in ps] for ps in self.template._payloads]
        return self._payloads

    @property
    def has_data(self) -> bool:
        """Whether some variant carries a payload."""
        return any(self.payloads)


class FunctionType(Type):
    """`Callable[[P1, ..., Pn], R]`: a pointer to a top-level function
    (spec 21). Compared structurally through its display name."""

    def __init__(self, params: List[Type], ret: Type) -> None:
        self.params = params
        self.ret = ret
        self.name = f"Callable[[{', '.join(str(p) for p in params)}], {ret}]"


class ListType(Type):
    """`List[T]` (spec 22). Compared structurally; use `list_of` so that
    `List[int]` is always the canonical `LIST_INT` object."""

    def __init__(self, elem: Type) -> None:
        self.elem = elem
        self.name = f"List[{elem}]"


LIST_INT = ListType(INT)


def list_of(elem: Type) -> ListType:
    return LIST_INT if elem is INT else ListType(elem)


class OptionType(Type):
    """`Option[T]` (spec 30). Use `option_of` so `Option[int]` is OPTION_INT."""

    def __init__(self, inner: Type) -> None:
        self.inner = inner
        self.name = f"Option[{inner}]"


class ResultType(Type):
    """`Result[T, E]` (spec 30). Use `result_of` so `Result[int, int]` is
    RESULT_INT_INT."""

    def __init__(self, ok: Type, err: Type) -> None:
        self.ok = ok
        self.err = err
        self.name = f"Result[{ok}, {err}]"


OPTION_INT = OptionType(INT)
RESULT_INT_INT = ResultType(INT, INT)


def option_of(inner: Type) -> OptionType:
    return OPTION_INT if inner is INT else OptionType(inner)


def result_of(ok: Type, err: Type) -> ResultType:
    return RESULT_INT_INT if ok is INT and err is INT else ResultType(ok, err)


class DictType(Type):
    """`Dict[K, V]` (spec 31): a reference to a heap hash table. K is int or
    string. Compared structurally."""

    def __init__(self, key: Type, value: Type) -> None:
        self.key = key
        self.value = value
        self.name = f"Dict[{key}, {value}]"


class TupleType(Type):
    """`tuple[T1, ..., Tn]` (spec 37): an immutable value, compared
    structurally."""

    def __init__(self, elems: List[Type]) -> None:
        self.elems = elems
        self.name = f"tuple[{', '.join(str(e) for e in elems)}]"


class ChannelType(Type):
    """`Channel[T]` (spec 44): a reference to a runtime channel."""

    def __init__(self, elem: Type) -> None:
        self.elem = elem
        self.name = f"Channel[{elem}]"


class PtrType(Type):
    """`ptr[T]` (spec 81): an opaque C pointer. Compared structurally."""

    def __init__(self, elem: Type) -> None:
        self.elem = elem
        self.name = f"ptr[{elem}]"


class Trait:
    """What a type can do (spec 109): a set of methods that `impl` gives to a
    type, or one of the builtin traits below, which follow from its parts."""

    def __init__(self, name: str, module: Optional[str]) -> None:
        self.name = name if module is None else f"{module}.{name}"
        self.module = module
        # Method name -> the key of its declaration.
        self.methods: Dict[str, Tuple[Optional[str], str]] = {}
        self.impls: Set[Type] = set()

    def __str__(self) -> str:
        return self.name

    def __deepcopy__(self, memo: Dict[int, Any]) -> "Trait":
        return self


EQ = Trait("Eq", None)
SHOW = Trait("Show", None)
ORD = Trait("Ord", None)
HASHABLE = Trait("Hashable", None)
BUILTIN_TRAITS: Dict[str, Trait] = {t.name: t for t in (EQ, SHOW, ORD, HASHABLE)}


class TypeVar(Type):
    """A type parameter of a generic function (spec 108) or type (spec 115), as
    its definition sees it: a type about which only its traits are known."""

    def __init__(self, name: str, bounds: Tuple[Trait, ...] = ()) -> None:
        self.name = name
        self.bounds = bounds

    def has(self, trait: Trait) -> bool:
        # What can be ordered or hashed can also be compared.
        return trait in self.bounds or trait is EQ and (ORD in self.bounds or HASHABLE in self.bounds)


def _var_has(t: Type, trait: Trait) -> bool:
    return isinstance(t, TypeVar) and t.has(trait)


def is_ordered(t: Type) -> bool:
    """Whether `<` works on `t`."""
    return is_numeric(t) or t is STRING or _var_has(t, ORD)


def implements(t: Type, trait: Trait) -> bool:
    if trait is EQ:
        return not_comparable(t) is None
    if trait is SHOW:
        return not_printable(t) is None
    if trait is ORD:
        return is_ordered(t)
    if trait is HASHABLE:
        return not_hashable(t) is None
    return _var_has(t, trait) or t in trait.impls


def _parts(t: Type) -> Optional[List[Type]]:
    """The types `t` is written with; None if it is a plain name."""
    if isinstance(t, FutureType):
        return [t.inner]
    if isinstance(t, (ChannelType, PtrType)):
        return [t.elem]
    if isinstance(t, FunctionType):
        return [*t.params, t.ret]
    if isinstance(t, (ListType, DictType, TupleType, OptionType, ResultType)):
        return components(t)
    if isinstance(t, _UserType) and t.args:
        return t.args
    return None


def _with_parts(t: Type, parts: List[Type]) -> Type:
    if isinstance(t, ListType):
        return list_of(parts[0])
    if isinstance(t, OptionType):
        return option_of(parts[0])
    if isinstance(t, ResultType):
        return result_of(parts[0], parts[1])
    if isinstance(t, TupleType):
        return TupleType(parts)
    if isinstance(t, FunctionType):
        return FunctionType(parts[:-1], parts[-1])
    if isinstance(t, (ClassType, EnumType)):
        assert t.template is not None
        return t.template.apply(parts)
    return type(t)(*parts)


def substitute(t: Type, binding: Dict[str, Type]) -> Type:
    """`t` with the type parameters in `binding` replaced (spec 108)."""
    if isinstance(t, TypeVar):
        return binding.get(t.name, t)
    parts = _parts(t)
    if parts is None:
        return t
    return _with_parts(t, [substitute(p, binding) for p in parts])


def moved(t: Type, find: Callable[[Optional[str], str], Optional[Type]]) -> Optional[Type]:
    """`t` with the classes and enums that `find` gives for a module and a name,
    which are those of another analysis of the program (spec 124). None if one
    is missing."""
    parts = []
    for p in _parts(t) or []:
        q = moved(p, find)
        if q is None:
            return None
        parts.append(q)
    if isinstance(t, (ClassType, EnumType)):
        new = find(t.module, t.short_name)
        if not isinstance(new, type(t)) or len(new.params) != len(parts):
            return None
        return new.apply(parts) if parts else new
    return _with_parts(t, parts) if parts else t


def layout(t: Type) -> str:
    """What the values of `t` are made of, with every class and enum in it. Two
    types with the same layout, from two analyses, have the same values."""
    found: Dict[Type, str] = {}

    def visit(x: Type) -> None:
        if x in found:
            return
        found[x] = str(x)
        if isinstance(x, ClassType):
            found[x] += str([(n, str(f)) for n, f in x.fields])
        elif isinstance(x, EnumType):
            found[x] += str(list(zip(x.variants, map(str, x.payloads), strict=True)))
        for part in [*components(x), *(_parts(x) or [])]:
            visit(part)
    visit(t)
    return "; ".join(found.values())


def type_vars(t: Type) -> Set[str]:
    """The names of the type parameters in `t`."""
    if isinstance(t, TypeVar):
        return {t.name}
    return {v for p in _parts(t) or [] for v in type_vars(p)}


def _vars(t: Type) -> List[TypeVar]:
    return [t] if isinstance(t, TypeVar) else [v for p in _parts(t) or [] for v in _vars(p)]


def match_type(pattern: Type, actual: Type, binding: Dict[str, Type]) -> bool:
    """Whether `actual` is `pattern` with some types for its type parameters.
    Adds those found to `binding`, and respects those already there. The type
    parameters in `actual` are the caller's own, and stand for themselves."""
    if isinstance(pattern, TypeVar):
        return binding.setdefault(pattern.name, actual) == actual
    want, have = _parts(pattern), _parts(actual)
    if want is None or have is None:
        return pattern == actual
    if isinstance(pattern, _UserType) and pattern.template is not getattr(actual, "template", None):
        return False
    return type(pattern) is type(actual) and len(want) == len(have) and all(
        [match_type(w, h, binding) for w, h in zip(want, have, strict=True)])


def is_integer(t: object) -> bool:
    return isinstance(t, IntType)


def is_numeric(t: Type) -> bool:
    return is_integer(t) or t is FLOAT


def is_compound(t: Type) -> bool:
    """Whether `==`, print() and str() work on `t` by its parts (spec 88)."""
    return isinstance(t, (ListType, DictType, TupleType, OptionType, ResultType, ClassType, EnumType))


def components(t: Type) -> List[Type]:
    """The types of the values a compound value holds; none for a leaf."""
    if isinstance(t, ListType):
        return [t.elem]
    if isinstance(t, DictType):
        return [t.key, t.value]
    if isinstance(t, TupleType):
        return t.elems
    if isinstance(t, OptionType):
        return [t.inner]
    if isinstance(t, ResultType):
        return [t.ok, t.err]
    if isinstance(t, ClassType):
        return [f for _, f in t.fields]
    if isinstance(t, EnumType):
        return [p for ps in t.payloads for p in ps]
    return []


def _find_leaf(t: Type, accepts: Callable[[Type], bool], seen: Set[Type]) -> Optional[Type]:
    if t in seen:
        return None
    seen.add(t)
    if is_compound(t):
        for c in components(t):
            bad = _find_leaf(c, accepts, seen)
            if bad is not None:
                return bad
        return None
    return None if accepts(t) else t


def not_printable(t: Type) -> Optional[Type]:
    """The type inside `t` (or `t` itself) that print() and str() cannot
    show, or None if there is none (spec 88)."""
    return _find_leaf(t, lambda x: is_integer(x) or x in (FLOAT, BOOL, STRING, BYTES) or _var_has(x, SHOW), set())


def not_comparable(t: Type) -> Optional[Type]:
    """Likewise for `==` (spec 88)."""
    return _find_leaf(
        t, lambda x: is_integer(x) or x in (FLOAT, BOOL, STRING, BYTES) or isinstance(x, PtrType)
        or _var_has(x, EQ), set())


def not_hashable(t: Type) -> Optional[Type]:
    """The type inside `t` (or `t` itself) that rules it out as a Dict key, or
    None (spec 90)."""
    seen: Set[Type] = set()

    def find(x: Type) -> Optional[Type]:
        if is_integer(x) or x is BOOL or x is STRING or _var_has(x, HASHABLE) or x in seen:
            return None
        if not isinstance(x, (TupleType, EnumType)):
            return x
        seen.add(x)
        return next((bad for bad in map(find, components(x)) if bad is not None), None)

    return find(t)


def contains_itself(t: Type) -> bool:
    """Whether a value of type `t` can hold another `t`, at any depth."""
    seen: Set[Type] = set()
    todo = list(components(t))
    while todo:
        c = todo.pop()
        if c == t:
            return True
        if c not in seen:
            seen.add(c)
            todo.extend(components(c))
    return False
