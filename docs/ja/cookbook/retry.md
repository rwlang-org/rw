# 時間制限付きの再試行

プログラム: [`retry.rw`](../../../examples/cookbook/retry.rw)

試したことは、失敗することも、返事がないこともあります。後者を扱うのが
`await_timeout` で、時間切れなら `None` になります。`cancel` は、もう誰も待っていない
ことを処理に伝えます。処理は `cancelled()` を見たときに止まり、見なければ最後まで動き
ます。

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

次に試すまでの待ち時間は毎回 2 倍にします。調子の悪いサーバーに要求が集中するのを
防ぐためです。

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

次の例では、1 回目は返事がなく、2 回目は失敗し、3 回目に成功します。

```text
attempt 1: timed out
attempt 2: connection refused
Ok("the answer")
attempt 1: timed out
attempt 2: connection refused
Err("gave up after 2 attempts: connection refused")
```
