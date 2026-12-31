# 3. Functions, conditions, and loops

Program: [`03_functions.rw`](../../examples/tutorial/03_functions.rw)

The parameters of a function and its result always have a type:

```rw
def area(width: int, height: int) -> int:
    return width * height
```

A function without a result has the type `void`. A parameter can have a default
value, and a call can name its arguments:

```rw
def greet(name: string, greeting: string = "hello") -> void:
    print(f"{greeting}, {name}")
```

```rw
greet("Ann")
greet("Bob", greeting="good morning")
```

Conditions use `if`, `elif`, and `else`. A condition is a `bool`:

```rw
def grade(score: int) -> string:
    if score >= 80:
        return "good"
    elif score >= 60:
        return "ok"
    else:
        return "try again"
```

`while` repeats as long as its condition is true:

```rw
def countdown(n: int) -> void:
    while n > 0:
        print(n)
        n -= 1
    print("go")
```

`for` with `range(1, 11)` counts from 1 to 10. `continue` goes on with the next
round, and `break` ends the loop:

```rw
total = 0
for i in range(1, 11):
    if i % 2 == 1:
        continue
    total += i
print(total)
```

The output of the whole program:

```text
12
hello, Ann
good morning, Bob
ok
3
2
1
go
30
```

---

Previous: [Variables and types](02-variables.md) · Next: [Lists, dicts, and strings](04-collections.md)
