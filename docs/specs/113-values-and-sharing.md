# Values, references, and sharing

## Context

What assignment, a call, `spawn`, and a closure do with a value was described in several
places, and the alternatives to the garbage collector were still listed as open
([#112](https://github.com/rwlang-org/rw/issues/112)). This spec puts the rules together
and decides what stays.

## Decision

- **Memory is garbage collected** (spec 67). There is no ownership in the language: no
  moves, no lifetimes, and no reference counts. Any value may be stored and passed
  anywhere.
- **The type decides whether a value is shared.** There is no `&`, and no way to pass a
  record by value or a list by reference.
- **Sharing between fibers is allowed, and synchronizing it is up to the program.** The
  compiler does not check it.

## Values and references

| Values | References |
|---|---|
| integers, `float`, `bool`, `string`, `Bytes`, `List`, tuples, `Option`, `Result`, enums | records, `Dict`, `Channel`, `Mutex`, `RWLock`, `CondVar` |

Values are immutable. That they may share memory inside cannot be observed.
References to records and dicts inside a value stay references: a copy of a
`List[Point]` has the same points.

| Operation | A value | A reference |
|---|---|---|
| `y = x`, an argument, `return`, a field, an element | a copy | the same object |
| Assigning to a parameter | changes only the local variable | the same: `p = Point(1, 2)` does not reach the caller, `p.x = 1` does |
| An argument of `spawn` | copied when `spawn` runs | shared with the new fiber |
| A variable captured by a closure | copied when the closure is made | shared with the closure |
| A result of `await`, a value sent on a channel | a copy | the same object |

A `Future` is a handle to a fiber and can be awaited once (spec 05).

## Between fibers

Values need no care: nobody can change them. A record or a dict that several fibers
reach does, as soon as one of them writes:

- guard it with a `Mutex` or an `RWLock`, for the readers too; or
- let one fiber own it, and send requests to that fiber over a channel; or
- send it over a channel and do not touch it afterwards.

Without that, an update such as `r.n += 1` can get lost. A field of several words, such
as a `string`, can be read half written. A `Dict` can lose its structure: a program with
eight fibers writing to one dict was seen to loop forever.

**Why no check?** Rust's rules need lifetimes and marker traits in every signature. A
dict that locks itself makes single operations safe, but not `if k not in d: d[k] = v`,
and all programs pay for it. Detecting races while running, as Go's `-race` does, fits
rw better and would not change the language. It is future work.

## Closing

The collector frees memory. It does not close files, sockets, or processes: when it runs
is not predictable, and a server would run out of descriptors first.

- A file or socket is an `int`, for all I/O functions (spec 50). Close it once.
- `with` and `defer` (spec 47) close at a known place. A record that owns a descriptor
  should have `close(self)`, so that `with` accepts it.

```rw
class File:
    fd: int

    def close(self) -> void:
        if self.fd >= 0:
            close(self.fd)
            self.fd = -1
```

- Using a closed descriptor is an ordinary error, `EBADF`. The system reuses the number
  for the next file, though, and then a stale copy reaches the wrong one. Setting the
  field to -1, as above, prevents this for everyone who goes through the record.

**Why not a type of its own?** It would have to be a reference to know that it is closed,
and each of `read`, `write`, `accept`, and `poll` would check it. The record above does
the same where it is wanted, and `int` keeps working with C libraries (spec 81).

## Non-Goals

- Finalizers.
- A race detector.
- Lists that change in place. Spec 29 has the reasons.

This spec changes no code.
