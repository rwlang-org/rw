# 6. When something can go wrong

Program: [`06_errors.rw`](../../examples/tutorial/06_errors.rw)

rw has no exceptions and no null. A function that may have no result says so in
its type: `Option[int]` is either `Some(n)` or `None`.

```rw
def find(names: List[string], name: string) -> Option[int]:
    for i, n in enumerate(names):
        if n == name:
            return Some(i)
    return None
```

To get at the value you have to deal with both cases, so you cannot forget one:

```rw
match find(names, "bob"):
    case Some(i):
        print(f"found at {i}")
    case None:
        print("not found")
```

`if case` is shorter when one case matters more:

```rw
if case Some(i) = find(names, "carol"):
    print(i)
else:
    print("no carol")
```

`Result[int, string]` also says why there is no value: `Ok(n)` or `Err(message)`.

```rw
def parse_age(text: string) -> Result[int, string]:
    match str_to_int(text):
        case Some(n):
            if n < 0:
                return Err(f"{n} is negative")
            return Ok(n)
        case None:
            return Err(f"`{text}` is not a number")
```

A `?` after such a call takes the value out of `Ok`. If it is an `Err`, the
function returns that `Err` at once:

```rw
def total_age(a: string, b: string) -> Result[int, string]:
    return Ok(parse_age(a)? + parse_age(b)?)
```

The output of the whole program:

```text
found at 1
no carol
total: 56
error: `x` is not a number
error: -1 is negative
```

---

Previous: [Your own types](05-records.md) · Next: [Doing things at the same time](07-spawn.md)
