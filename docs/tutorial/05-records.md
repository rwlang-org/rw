# 5. Your own types

Program: [`05_records.rw`](../../examples/tutorial/05_records.rw)

A `class` groups fields, and the functions that work on them:

```rw
class Account:
    owner: string
    balance: int = 0

    def deposit(self, amount: int) -> void:
        self.balance += amount

    def describe(self) -> string:
        return f"{self.owner}: {self.balance}"
```

You make one by calling the class. `balance` has a default, so it can be left out:

```rw
a = Account(owner="Ann")
a.deposit(100)
print(a.describe())
```

Unlike a number, such a value is shared, not copied:

```rw
# b is the same account, not a copy.
b = a
b.deposit(50)
print(a.balance)
```

An `enum` is a type that is one of several variants. Each can carry values:

```rw
enum Shape:
    Circle(float)
    Rect(float, float)
    Empty
```

`match` picks the branch for the variant and gives names to its values. If you
forget a variant, `rwc` tells you:

```rw
def area(s: Shape) -> float:
    match s:
        case Shape.Circle(r):
            return 3.14 * r * r
        case Shape.Rect(w, h):
            return w * h
        case Shape.Empty:
            return 0.0
```

The output of the whole program:

```text
Ann: 100
150
3.14
6.00
0.00
```

---

Previous: [Lists, dicts, and strings](04-collections.md) · Next: [When something can go wrong](06-errors.md)
