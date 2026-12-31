# Retry with a timeout

Program: [`retry.rw`](../../examples/cookbook/retry.rw)

An attempt may fail, or it may hang. `await_timeout` handles the second case: it
gives `None` when the time is up. `cancel` tells the task that nobody waits for it
any more; it stops when it looks at `cancelled()`, or else runs to its end:

```rw
def try_once(attempt: int, timeout_ms: int) -> Result[string, string]:
    f = spawn flaky(attempt)
    match await_timeout(f, timeout_ms):
        case Some(r):
            return r
        case None:
            cancel(f)
            return Err("timed out")
```

Between the attempts, wait twice as long each time, so that a server in trouble is
not flooded:

```rw
def retry(attempts: int, timeout_ms: int) -> Result[string, string]:
    wait = 10
    last = ""
    for attempt in range(1, attempts + 1):
        match try_once(attempt, timeout_ms):
            case Ok(v):
                return Ok(v)
            case Err(e):
                print(f"attempt {attempt}: {e}")
                last = e
        if attempt < attempts:
            sleep(wait)
            wait *= 2
    return Err(f"gave up after {attempts} attempts: {last}")
```

Here the first attempt hangs, the second fails, and the third works:

```text
attempt 1: timed out
attempt 2: connection refused
Ok("the answer")
attempt 1: timed out
attempt 2: connection refused
Err("gave up after 2 attempts: connection refused")
```
