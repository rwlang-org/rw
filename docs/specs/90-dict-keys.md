# 90. Hashable `Dict` keys

Issue: #267

## Context

A `Dict` key was `int` or `string` (spec 31). A grid keyed by coordinates, or a
table keyed by an enum, had to encode its keys by hand.

## Goals

- Keys of every integer type, `bool`, enums, and tuples
- The behavior of dicts otherwise unchanged: insertion order, literals,
  iteration, `in`, and `==`

## Non-Goals

- Records and other user-defined hashing (#104)
- `float`: NaN is not equal to itself
- `List`, `Bytes`, `Option`, and `Result` keys
- Compound assignment with a computed key; `d[(x, y)] += 1` still needs the key
  in a variable

## Hashable types

A type is hashable when it is an integer type, `bool`, or `string`, or when it
is a tuple or an enum whose values are all hashable. These values never change,
so a key cannot be modified while it is in a dict. A recursive enum may be a
key.

Any other key type is an error that names the offending part:

```
Dict keys must be integers, bool, string, enums or tuples of them,
found `tuple[int, float]`: it contains `float`
```

A declaration may use an enum as a key before the enum's payloads are resolved,
so the check for types in classes, aliases, and payloads runs after all of them.

A literal key takes the key type: `d[7]` with `d: Dict[u8, int]`.

## Implementation

`int` and `string` keys keep their code in the runtime. For any other key type
the compiler generates `hash(key*)` and `eq(key*, key*)`, and passes them to
`rw_dict_new_keyed` with the size of the key. `eq` is the `==` of spec 88. The
hash folds the parts with `rw_hash_int` and `rw_hash_str`, and an enum starts
with the index of its variant.

An entry places the value at the next multiple of 8 after the key.
`dict_keys` still copies keys at their own size, which is the element size of
`List[K]`.

The runtime cannot show such a key, so for `d[k]` the compiler tests the lookup
and passes the key's text to `rw_dict_missing`:

```
rw: dict key not found: (1, "a")
```

## Verification

`tests/test_dict_keys.py` runs 32,000 random updates and removals, with
collections, on dicts keyed by tuples and by a recursive enum, and compares
them with an `int`-keyed dict. Example: `examples/dict_keys.rw`.
