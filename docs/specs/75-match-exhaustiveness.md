# 75. Exhaustiveness check for value `match`

Issue: #13

## Behavior

A value match (specs 38 and 74) that some value of its target type
matches no arm of gets the `non-exhaustive-match` warning (spec 73):

```text
warning[non-exhaustive-match]: match does not cover every value: `(false, false)` is not matched
  --> app.rw:8:5
   |
 8 |     match (a, b):
   |     ^^^^^
   = help: add a `case _:` arm, or a `case` for the missing values
```

- `int` and `string` have more values than any list of literals, so only
  a catch-all arm (`_` or a name) covers them. The message then names the
  type: ``match does not cover every `int` value``.
- `bool` is covered by `true` and `false`.
- A tuple is covered when the arms cover every combination of its
  elements. The message shows one value that no arm matches, with `_`
  standing for any `int` / `string` element: `` `(false, _)` is not
  matched``. When every element of that value is `_`, the message names
  the type instead.
- Patterns joined by `|` count as separate rows.

The semantics do not change: a match that no arm matches still runs
nothing (spec 38). The warning can be turned off with
`-W no-non-exhaustive-match`, or made an error with `--warn-as-error`.

The same analysis decides whether the `match` counts as returning: it
does when it is exhaustive and every arm returns. Before this spec only a
catch-all arm or `true` + `false` counted, so a covered tuple of bools
without `case _:` needed a dead `return` after it; now it does not.

## Design notes

- The check is the usual pattern-matrix algorithm: expand a tuple column
  into its elements, split a `bool` column into its two values, and keep
  only the catch-all rows for an `int` / `string` column. A column list
  that runs out with no rows left yields the missing value. Matches in rw
  are small, so the exponential worst case does not matter.
- It is a warning rather than an error because Python-style matches that
  fall through on purpose are common (e.g. dispatching on a few command
  names), and making them an error would break existing programs.
- Option / Result matches (specs 10, 11) already require both arms in the
  syntax, so they are not checked here.
