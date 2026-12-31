# 7. Doing things at the same time

Program: [`07_spawn.rw`](../../examples/tutorial/07_spawn.rw)

This function takes a while, as reading from the network would:

```rw
def fetch(name: string, ms: int) -> string:
    sleep(ms)                 # stands for a slow network request
    return f"data of {name}"
```

`spawn` starts a call and goes on without waiting. It gives a `Future[string]`:
a `string` that will be there later. `await` waits for it:

```rw
a = spawn fetch("a", 200)
b = spawn fetch("b", 200)
print("both are running")
print(await a)
print(await b)
```

Both calls wait at the same time, so this takes 200 milliseconds and not 400.
The tasks are fibers, not threads of the operating system. They are cheap:
a program can have 100,000 of them.

For many tasks, make a list of them and wait for all:

```rw
tasks = [spawn fetch(f"page {i}", 200) for i in range(1, 4)]
for page in await_all(tasks):
    print(page)
```

The results come in the order of the list, not in the order they finish.

The last lines measure the time. One after the other, the five requests would
take 1000 milliseconds:

```rw
elapsed = time_ms() - start
print(elapsed < 800)      # five requests of 200 ms each
```

The output of the whole program:

```text
both are running
data of a
data of b
data of page 1
data of page 2
data of page 3
true
```

---

Previous: [When something can go wrong](06-errors.md) · Next: [Channels](08-channels.md)
