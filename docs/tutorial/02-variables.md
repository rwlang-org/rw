# 2. Variables and types

Program: [`02_variables.rw`](../../examples/tutorial/02_variables.rw)

A variable starts to exist when you first give it a value:

```rw
# The type of a variable comes from its first value.
apples = 3
price = 1.5
name = "Ann"
open = true
```

These are the basic types: `int` for whole numbers, `float` for numbers with a
fraction, `string` for text, and `bool` for `true` and `false`. The type can
also be written out:

```rw
# You can also write it.
count: int = 10
```

A variable can take a new value, but only of the same type. `apples = "three"`
is an error, and `rwc` reports it before the program runs.

```rw
apples = apples + 2
count -= 1
```

rw does not turn an `int` into a `float` by itself. Use `float(...)`, and
`int(...)` for the other way:

```rw
# int and float do not mix by themselves.
total = float(apples) * price
print(f"{name} pays {total:.2f}")
```

Text that starts with `f"` can contain expressions in `{}`. The part after `:`
says how to show the value; `.2f` means two digits after the point.

Dividing two `int`s gives an `int`:

```rw
# / on ints drops the fraction; % is the remainder.
print(7 / 2)
print(7 % 2)
```

The output of the whole program:

```text
5
9
Ann pays 7.50
3
1
the shop is open
```

---

Previous: [Hello, rw](01-hello.md) · Next: [Functions, conditions, and loops](03-functions.md)
