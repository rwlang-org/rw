# 8. Channels

Program: [`08_channels.rw`](../../examples/tutorial/08_channels.rw)

Tasks hand values to each other through a channel. One side sends, the other
receives. This worker takes numbers until the channel is closed and empty:

```rw
def square_worker(jobs: Channel[int], results: Channel[int]) -> int:
    done = 0
    for n in jobs:            # ends when jobs is closed and empty
        chan_send(results, n * n)
        done += 1
    return done
```

`chan_new(10)` makes a channel that holds up to 10 values. When it is full, sending
waits. Three workers share the jobs:

```rw
jobs: Channel[int] = chan_new(10)
results: Channel[int] = chan_new(10)
workers = [spawn square_worker(jobs, results) for i in range(3)]
```

```rw
for n in range(1, 6):
    chan_send(jobs, n)
chan_close(jobs)
done = 0
for d in await_all(workers):
    done += d
print(f"{done} jobs done")
chan_close(results)
```

Close a channel when nothing more will be sent; the loops over it then end.
Each worker returns how many jobs it did.

`select` waits for several things and takes the first that is ready, here a
value or 50 milliseconds:

```rw
slow: Channel[string] = chan_new(0)
select:
    case chan_recv(slow) as v:
        print("got a value")
    case timeout(50):
        print("nothing came")
```

The output of the whole program:

```text
5 jobs done
55
nothing came
```

---

Previous: [Doing things at the same time](07-spawn.md) · Next: [Several files, and tests](09-modules.md)
