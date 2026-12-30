# 99. `for` over records with `next`

Issue: #270

## Context

`for` knew a fixed set of types. A program that reads lines or tokens had to
collect them in a list first, or use `while true:` with a `match`.

## Goals

- `for x in r` for a record with `next(self) -> Option[T]`
- `for line in bufio.reader(fd)`

## Non-Goals

- A trait or interface for it (#104), and functions over any iterable (#105)
- `yield` and generators
- A separate method that starts an iteration, such as `iter(self)`
- `enumerate`, `zip`, and `in` for records

## Rules

The check looks at the method alone, as `with` does for `close`: `next` takes only
`self` and returns an `Option`. When traits arrive, a record that fits keeps
working.

The expression after `in` is evaluated once. Each round calls `next`; `None` ends
the loop, and `continue` goes to the next call. After `None` or a `break`, `next` is
not called again by that loop.

A loop uses up the record, since the state is in it. A type that can be walked
many times has a method that returns a new record, `for x in tree.walk():`.

An `Option` as an element is no problem: `Some(None)` is an element.

## Generators

A `yield` could run the producer in a fiber of its own and hand over values
through a channel. This is possible today with `spawn` and `for x in ch`, with an
explicit capacity and an explicit end. `next` costs one call per element.
