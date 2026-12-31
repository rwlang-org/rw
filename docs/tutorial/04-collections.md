# 4. Lists, dicts, and strings

Program: [`04_collections.rw`](../../examples/tutorial/04_collections.rw)

A list holds values of one type, in order. The first one has the index 0:

```rw
scores = [70, 85, 92]
print(scores[0])
print(len(scores))
for s in scores:
    print(s)
```

The value of a list never changes: there is no `scores[0] = 1`. This makes it safe
to share a list between tasks that run at the same time, as in lesson 7.
Instead you make new lists, with `list_push` or with a comprehension:

```rw
# A list never changes. list_push gives a new one.
more = list_push(scores, 60)
passed = [s for s in more if s >= 70]
print(passed)
```

A dict finds a value by its key, and it can change:

```rw
ages = {"ann": 31, "bob": 25}
ages["carol"] = 40
if "bob" in ages:
    print(ages["bob"])
for name, age in dict_items(ages):
    print(f"{name} is {age}")
```

Reading a key that is not there stops the program, so check with `in` first, or
use `dict_get`, which lesson 6 makes clear.

Functions for text start with `str_`:

```rw
line = "red,green,blue"
for color in str_split(line, ","):
    print(str_upper(color))
```

The output of the whole program:

```text
70
3
70
85
92
[70, 85, 92]
25
ann is 31
bob is 25
carol is 40
RED
GREEN
BLUE
```

---

Previous: [Functions, conditions, and loops](03-functions.md) · Next: [Your own types](05-records.md)
