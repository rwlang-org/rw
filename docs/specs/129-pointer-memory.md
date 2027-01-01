# Memory through C pointers

## Context

`ptr[T]` was opaque ([spec 81](81-extern-c.md)): rw could pass pointers around, but not see what
they point to. Many C functions give a result through a pointer, and a program without an operating
system reaches its devices through addresses. This is step 3 of
[#230](https://github.com/rwlang-org/rw/issues/230).

```rw
extern "c" def frexp(x: float, exponent: ptr[i32]) -> float

def main() -> int:
    exponent: ptr[i32] = ptr_new(0)
    mantissa = frexp(48.0, exponent)
    print(f"{mantissa} * 2^{ptr_load(exponent)}")    # 0.75 * 2^6
    return 0
```

## Goals

- Read and write the types that can be passed to C: integers, `float`, `bool`, and `ptr[T]`.
- Arithmetic on pointers, and conversion to and from addresses and other pointer types.
- Volatile accesses, for the registers of devices.

## Non-Goals

- Operators (`*p`, `p[i]`, `p + 1`). Access to raw memory should stand out in a program.
- Checks. There is nothing to check against.
- Structs with the layout of C, and pointers to records, strings, and lists of rw, whose layout is
  not promised.
- Atomic accesses, barriers, and accesses that are not aligned.
- Assembly and a target without an operating system: steps 4 and 5 of the issue.

## The functions

| Function | Meaning |
|---|---|
| `ptr_new(v: T) -> ptr[T]` | new memory that holds `v`; freed by the GC when nothing points to it |
| `ptr_load(p: ptr[T]) -> T` | the value at `p` |
| `ptr_store(p: ptr[T], v: T) -> void` | writes `v` |
| `ptr_load_volatile`, `ptr_store_volatile` | the same, as accesses that the optimizer must keep as they are and in their order |
| `ptr_add(p: ptr[T], n: int) -> ptr[T]` | `n` elements further |
| `ptr_cast(p: ptr[T]) -> ptr[U]` | the same address as another type |
| `ptr_addr(p: ptr[T]) -> usize` | the address |
| `ptr_from_addr(a: usize) -> ptr[T]` | the pointer with an address |

- Where a type is expected, `ptr_new`, `ptr_cast`, and `ptr_from_addr` take it, as `ptr_null` does.
  Without one, `ptr_new(1)` is a `ptr[int]`, `ptr_from_addr(a)` a `ptr[void]`, and `ptr_cast(p)` an
  error.
- `ptr_load`, `ptr_store`, and `ptr_add` need to know the size of an element, so `ptr[void]` has to
  be converted first.
- The GC finds pointers in memory of `ptr_new`, but not in that of C (`malloc`). What is stored only
  there may be freed.
- Volatile orders accesses for the compiler, not for the processor or between threads.
- The names were not reserved before. A program that has a function with one of them keeps it.

## Implementation

- Sema: `_check_ptr_memory`.
- Irgen: `_emit_ptr_memory`. `ptr[T]` stays an `i8*`, and is converted to the type of the element for
  each access. llvmlite has no volatile accesses, so two small subclasses of its instructions write
  the keyword.

## Tests

`tests/test_c_memory.py`: every type at `-O0` and `-O2`, that neighbors are not touched, cells under
garbage collection, that volatile accesses survive `-O2`, and the errors. `examples/c_memory.rw`
uses it with libc.
