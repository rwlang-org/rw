# rw `RWLock` and `CondVar`

Issue: #26

## Context

`Mutex` (spec 46) serializes every access. Shared state that is read far
more often than written (a config, a routing table, a cache) wants many
readers at once. Waiting for a condition ("the queue is not empty", "the
server is ready") under a lock wants a condition variable. Channels
(spec 44) cover many such cases, but not all: a condition over shared
state that several fibers change is awkward to express as messages.

## Goals

- `RWLock` (a reference) with `rwlock_new()`, `rwlock_lock_read(l)`,
  `rwlock_unlock_read(l)`, `rwlock_lock_write(l)`, `rwlock_unlock_write(l)`
- `CondVar` (a reference) with `cond_new()`, `cond_wait(c, m)`,
  `cond_signal(c)`, `cond_broadcast(c)`, used with a `Mutex`
- Waiting parks the fiber (its worker runs others); the main thread can
  wait too
- Unlocking an `RWLock` in a mode it is not held in aborts

## Non-Goals

- `RWLock[T]` / `Mutex[T]` wrapping a value
- `with` for an `RWLock` (it would need a way to pick read or write)
- `try_lock` variants, timed waits, upgrading a read lock to a write lock,
  recursive locking

## Semantics

`RWLock`:

- Any number of readers, or exactly one writer, hold the lock at a time.
- Waiters form one FIFO queue. A reader that arrives while a writer holds
  the lock or while anyone is queued joins the queue, so a waiting writer
  is not starved by a stream of readers.
- When the lock is released, the head of the queue gets it: a writer once
  no reader is left, or the run of readers up to the next writer together.

`CondVar`:

- `cond_wait(c, m)` requires `m` to be locked by the caller. It atomically
  unlocks `m` and starts waiting on `c`, then, once woken, locks `m` again
  before returning. "Atomically" means a `cond_signal` sent after `m` was
  released cannot be lost.
- `cond_signal(c)` wakes the longest-waiting waiter; `cond_broadcast(c)`
  wakes all of them. With no waiter, both do nothing (the signal is not
  remembered).
- There are no spurious wakeups, but another fiber can lock `m` and change
  the state between the signal and the waiter's relock, so the condition
  must be rechecked in a `while` loop.

## Design

Both reuse the channel's waiter queue (spec 44) and the park pattern of
`Mutex`: a waiter is pushed onto the queue under the object's internal
pthread mutex and parks with `rw_sched_park_commit`, whose commit releases
that mutex only after the fiber's context is saved (spec 24). A non-fiber
thread waits on a pthread condition variable in the waiter instead.

- `rw_rwlock` keeps a reader count, a writer flag, and the queue; a
  waiter's `value` field marks whether it wants to write. Unlocking hands
  the lock to the head of the queue (`rwlock_grant`), so, as with `Mutex`,
  a newcomer cannot barge in front of waiting fibers.
- `rw_cond_wait` takes the CondVar's internal mutex, unlocks `m`, and then
  queues and parks. A signaller needs the same internal mutex to pop a
  waiter, which is what makes "unlock and wait" atomic. The lock order is
  always CondVar internal mutex, then `m`'s internal mutex.

Layers touched: sema / irgen / runtime (3).

## Tests

- `runtime/fiber/test_rwlock.c`: 10 writers and 40 readers on 4 workers
  check that a writer is alone and readers see consistent state, and that
  several readers held the lock at once; producers and consumers pass 1600
  items through a bounded buffer with a `Mutex` and two `CondVar`s while
  the main thread waits on a third.
- `examples/rwlock_cond.rw`: the same two patterns in rw. Without the
  RWLock calls, the readers see inconsistent state.
