# 103. Sends and timeouts in `select`

Issue: #278

## Context

`select` (spec 78) could only receive. Waiting for room in a channel, or giving up
after a while, took an extra fiber per wait.

## Goals

- `case chan_send(ch, v):`
- `case timeout(ms):`
- A fair choice between ready sends and receives
- On fibers and on the main thread

## Non-Goals

- `chan_send` / `chan_recv` with a timeout argument. A two-arm select does this.
- `await` or I/O as a case
- Switching a case off at run time

## Rules

Exactly one arm runs, and only the operation of that arm has happened. All operands
are evaluated first, in source order, including values that end up unsent.

Ready cases are tried from a random start, sends and receives alike. A ready case
wins over an expired timeout, so `timeout(0)` tries every case once. `case _:` and
`timeout` exclude each other: with `case _:` a select never waits.

`timeout` is only special as a case. It is not a builtin and stays free as a name.

Sending on a closed channel aborts, also when the channel is closed during the wait.

## Runtime

A blocked select queues a waiter per case, on the senders or the receivers of the
channel. Senders in a queue may now belong to a select, so whoever pops one claims
it first, as for receivers. A select never meets its own waiters: it tries all cases
before it queues any, with every channel locked.

The timeout is one more party that claims `fired`, from the timer thread. It is
started before the channel locks are released, and in a fiber only after the context
is saved (spec 24).

When a channel wins, the timer is cancelled. Leaving it in the heap until its
deadline, as I/O timeouts do (spec 53), would pile up entries in a loop with a long
timeout. For this the heap tells each cancellable timer its position. If the timer
thread has already taken the timer out, the select waits for the few instructions
until the callback is done, because the timer lives on the stack of the select.

`test_select.c` runs a ring of fibers that send and receive in the same select with
timers racing them, and checks that no value is lost or doubled.
