# Parallel map

Program: [`parallel_map.rw`](../../examples/cookbook/parallel_map.rw)

Start one task for each element and wait for all. The results are in the order of
the input:

```rw
def fetch_all(urls: List[string]) -> List[string]:
    return await_all([spawn fetch(u) for u in urls])
```

Often the other side does not like a thousand requests at once. A channel with
`limit` places works as a gate: a task puts a value in before it starts and takes
one out when it is done. `defer` does the latter however the function returns:

```rw
def fetch_in_slot(url: string, slots: Channel[bool]) -> string:
    chan_send(slots, true)    # waits while all places are taken
    defer chan_recv(slots)
    return fetch(url)

def fetch_limited(urls: List[string], limit: int) -> List[string]:
    slots: Channel[bool] = chan_new(limit)
    return await_all([spawn fetch_in_slot(u, slots) for u in urls])
```

The same for both, with the time they take:

```rw
urls = [f"/page/{i}" for i in range(1, 7)]

start = time_ms()
for page in fetch_all(urls):
    print(len(page))
print(time_ms() - start < 200)     # 6 x 50 ms would be 300

start = time_ms()
pages = fetch_limited(urls, 2)
print(pages[5])
print(time_ms() - start >= 150)    # three rounds of two
```

```text
20
20
20
20
20
20
true
<html>/page/6</html>
true
```

For work that only computes, more tasks than processors do not help; see
`RW_WORKERS` in the [language reference](../language.md#113-environment-variables).
