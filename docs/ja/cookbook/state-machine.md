# 状態機械

プログラム: [`state_machine.rw`](../../../examples/cookbook/state_machine.rw)

状態と出来事を、それぞれ `enum` で表します。値は、その状態で意味のあるものだけを
持たせます。追跡番号があるのは発送済みの注文だけです。

```rw
enum State:
    New
    Paid(int)
    Shipped(string)
    Cancelled
```

許される動きを 1 つの関数にまとめます。それ以外は `Err` になるので、誤って状態が
変わることはありません。

```rw
def next(state: State, event: Event) -> Result[State, string]:
    match (state, event):
        case (State.New, Event.Pay(amount)):
            return Ok(State.Paid(amount))
        case (State.Paid(_), Event.Ship(tracking)):
            return Ok(State.Shipped(tracking))
        case (State.New, Event.Cancel) | (State.Paid(_), Event.Cancel):
            return Ok(State.Cancelled)
        case _:
            return Err(f"cannot do {event} when {state}")
```

許されない動きがあると、`?` がそこで止めます。

```rw
def run(events: List[Event]) -> Result[State, string]:
    state: State = State.New
    for e in events:
        state = next(state, e)?
        print(f"-> {state}")
    return Ok(state)
```

```text
-> State.Paid(500)
-> State.Shipped("JP-1")
Ok(State.Shipped("JP-1"))
-> State.Paid(500)
-> State.Shipped("JP-2")
Err("cannot do Event.Cancel when State.Shipped(\"JP-2\")")
```

`case _` があると、種類を増やしてもコンパイルは通ります。増やすたびに扱いを決めたい
ときは、`case _` を使わずにすべての組を書くと、`rwc` が漏れを知らせます。
