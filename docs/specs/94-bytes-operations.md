# 94. Bytes: literals, indexing, slicing, `+`, and text

Issue: #273

## Context

`Bytes` came in with `len` and `==` only (spec 08). Reading a binary header or
building a frame had to go through `string`, where an element is a one-byte
string and not a number.

## Goals

- `b"..."` and `b"""..."""`
- `b[i]`, `for x in b`, and `x in b` with `u8` elements; `enumerate` and `zip`
- `b[a:b]` and `+`
- `bytes_from_list(List[u8]) -> Bytes` and `list_from_bytes(Bytes) -> List[u8]`
- `print`, `str`, f-strings, and `assert_eq`, also inside compound types

## Non-Goals

- `Bytes` literals as constants, default values, or patterns
- `<` on `Bytes`, and `Bytes` as a dict key
- Searching for a sequence of bytes; `in` takes one `u8`
- Reading or writing integers of several bytes in a given byte order
- A mutable byte buffer

## Rules

An element is a `u8`, so arithmetic and comparison with integer literals work
without a conversion. This differs from `string` on purpose: text is compared
with text, and bytes with numbers.

Indexing follows strings and lists: a negative index counts from the end, and an
index out of range stops the program with `rw: Bytes index out of range`. Slice
bounds are clamped.

A literal holds ASCII characters and the escapes of spec 93, except `\u{...}`.
`\xNN` goes up to `ff`, since here it can only mean a byte. Other characters are
an error, because their bytes would depend on the encoding.

The text of a `Bytes` is a literal that gives the same value. Bytes from `80` up
are written as `\xNN`, and the others as in quoted strings (spec 88).
`str(b)` is this text; `str_from_bytes(b)` gives the bytes as a string.

## Implementation

`Bytes` has the representation of `string`, `{len, ptr}`, so slices, `+`, and
the search of `in` use the string functions of the runtime. New there are
`rw_bytes_at` and `rw_bytes_repr`.

Lists and `Bytes` are both immutable, and the elements of a `List[u8]` are
stored as single bytes. The conversions share the data. The list has a capacity
equal to its length, so a push copies it.
