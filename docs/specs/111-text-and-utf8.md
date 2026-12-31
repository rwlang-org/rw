# Text and UTF-8

## Context

What "one character" of a `string` is was open
([#106](https://github.com/rwlang-org/rw/issues/106)). The issue proposed a `char` type
with literals such as `'a'`, and an error for `s[i]`. Since then `string` has settled as
an immutable byte string (specs 07, 18, 28), and `\u{...}` in literals and `chr` produce
UTF-8. This spec keeps that model, and adds what was missing: finding the characters.

```rw
import utf8

s = "aé日"
print(len(s))              # 6
print(utf8.count(s))       # 3
print(utf8.chars(s))       # ["a", "é", "日"]
print(utf8.codepoints(s))  # [97, 233, 26085]
```

## Decision

| Question | Answer |
|---|---|
| Encoding | UTF-8: source files, literals, `chr`, and the `utf8` module |
| Is a `string` always valid UTF-8? | No. It holds any bytes; `utf8.valid` checks |
| `len(s)`, `s[i]`, `s[a:b]`, `for c in s` | Bytes, as today |
| Type of a code point | `int` |
| Type of a character | `string`, of one or more bytes |
| `'a'` | A string, as today. There is no character literal |

- **Bytes, not code points, for `s[i]`.** An index has to be fast, and with UTF-8 only a
  byte index is. The positions that `str_find` returns are byte positions as well, and
  slicing at them never cuts a character: UTF-8 guarantees it. Text that is ASCII, or
  that is only split, searched, and joined, needs nothing else.
- **No error for `s[i]`.** Parsers of protocols, JSON, and paths look for ASCII bytes
  and use it all the time. Forbidding it would break them for no gain.
- **No `char`.** It would be an `int` with fewer operations, plus conversions to and from
  `int` and `string`, and a third kind of literal. `chr` and `utf8.decode` already speak
  `int`. What a reader sees as one character can be several code points (`e` and a
  combining accent), so a `char` would not be "a character" either.
- **No check when a string is made.** `str_from_bytes` of data from a file or a socket
  keeps every byte, so a program can copy a file name or a request that is not UTF-8.
  A program that needs valid text asks for it once, where the data comes in.

## Goals

- `stdlib/utf8.rw`, written in rw, without new builtins.

## Non-Goals

- Grapheme clusters, normalization, display width, and case conversion outside ASCII.
  They need Unicode's tables, which change every year.
- Other encodings.

## The module

| Function | Result |
|---|---|
| `decode(s, i) -> tuple[int, int]` | The code point that starts at byte `i`, and its length in bytes |
| `count(s) -> int` | The number of characters |
| `chars(s) -> List[string]` | The characters. Joined, they give `s` again |
| `codepoints(s) -> List[int]` | The code points |
| `from_codepoints(cps) -> string` | The text of these code points, as `chr` gives it |
| `valid(s) -> bool` | Whether all of `s` is valid UTF-8 |

Valid means what the Unicode standard says: no overlong forms, no surrogates, nothing
above U+10FFFF. A byte that is not part of a valid sequence counts as one character, with
the code point U+FFFD and the length 1. So every string has characters, a loop over them
always ends, and `chars` loses nothing. `decode` gives `(0xFFFD, 0)` for an `i` outside
the string.

A U+FFFD that is really in the text has the length 3, so `decode` tells the two apart.

## Effect on existing programs

None: no existing function changes. A program that counted or cut text by bytes and meant
characters can move to `utf8.count` and `utf8.chars`.

## Tests

- `tests/test_e2e_utf8.py`: about 5,600 byte strings at the edges of the rules, compared
  with Python's decoder; a text of 400,000 characters.
- `examples/utf8_basic.rw` (expected output).
