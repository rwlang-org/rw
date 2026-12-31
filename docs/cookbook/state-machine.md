# State machine

Program: [`state_machine.rw`](../../examples/cookbook/state_machine.rw)

Use an `enum` for the states and one for the events. A variant carries only the
values that exist in that state: only a shipped order has a tracking number.

```rw
enum State:
    New
    Paid(int)
    Shipped(string)
    Cancelled
```

One function has every allowed move. It gives an `Err` for all others, so nothing
is changed by accident:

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

`?` stops at the first move that is not allowed:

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

`case _` accepts new events silently. Leave it out and write all the pairs if
`rwc` should make you decide about each new state.
