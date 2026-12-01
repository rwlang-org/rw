# 78. select over channel receives

Issue: #27

## Goals

- A `select:` statement that waits on several channels at once and runs
  the arm of the first one that can deliver:

  ```rw
  select:
      case chan_recv(jobs) as job:
          handle(job)
      case chan_recv(quit):
          return 0
      case _:
          print("idle")
  ```

- `case chan_recv(ch) as name:` binds `name: Option[T]` for a
  `Channel[T]`: `Some(v)` for a value, `None` when the channel is closed
  and drained (the same result as `chan_recv`). `as name` is optional.
- An optional last `case _:` makes the select non-blocking: it runs when
  no channel is ready.
- The channels of one select may have different element types, and the
  same channel may appear more than once.
- When several channels are ready, one is chosen at random, so a busy
  channel cannot starve the others.
- Works on fibers (the fiber parks) and on the main thread.

## Non-Goals

- Send cases (`case chan_send(ch, v):`). They need a second kind of
  select waiter on the senders' queues; a later spec.
- Timeouts as a case. Use a channel fed by a fiber that sleeps, or
  `case _:` in a loop.
- Disabling a case at run time (Go's nil channel). A closed channel is
  always ready, so a loop that keeps selecting on it after it closed
  sees `None` each time; track closed channels in variables.

## Syntax

`select` is not a keyword: a line that is exactly `select:` starts the
statement, and `select` stays usable as a name elsewhere. The body holds
one or more `case chan_recv(<expr>) [as <name>]:` arms and at most one
`case _:`, which must come last. A select without any `chan_recv` arm is
an error.

Exactly one arm runs. The statement counts as returning when every arm
returns.

## Runtime

```c
int64_t rw_chan_select(rw_chan **chs, int64_t n, void **outs,
                       int8_t *oks, int8_t has_default);
```

It returns the index of the case that fired, or -1 for the default,
having received into `outs[i]` with the Option tag in `oks[i]`.

1. Lock every distinct channel in address order. Other channel
   operations hold one channel lock at a time, so this cannot deadlock.
2. Starting at a random case, try to receive without waiting (a buffered
   value, a waiting sender, or "closed"). The first that succeeds wins.
3. Otherwise, with a default, unlock and return -1.
4. Otherwise push one waiter per case on each channel's receiver queue.
   All of them point to one shared `rw_select` record whose `fired` field
   starts at -1. Park (a fiber) or wait on a condition variable (a thread
   that is not a fiber). The park commit releases every channel lock only
   after the fiber's context is saved (spec 24). It copies the lock list
   to its own stack first, because the fiber may be resumed elsewhere as
   soon as the first lock is released.
5. A sender or `chan_close` that pops a select waiter first claims it with
   a compare-and-swap of `fired` from -1 to the case index. If the claim
   fails, another case already won; the waiter is dropped and the next
   receiver is tried.
6. After waking, the select takes its losing waiters off their queues
   (locking each channel in turn) before its stack frame, where the
   waiters live, goes away.

## Compilation

irgen evaluates the channel expressions in arm order into an array,
allocates a receive slot per case, calls `rw_chan_select`, and switches
on the result. Each arm builds its `Option[T]` from the tag and the slot,
like `chan_recv` does.
