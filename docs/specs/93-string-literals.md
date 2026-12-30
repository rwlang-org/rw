# 93. String literals: `\x`, `\u{...}`, raw, and multi-line

Issue: #272

## Context

A string had six escapes and ended on its line. Terminal colors, characters
that are hard to type, patterns full of backslashes, and longer texts had no
direct form.

## Goals

- `\xNN` and `\u{N...}`
- Raw strings, `r"..."`
- Multi-line strings, `"""..."""`, also with `f` and `r`

## Non-Goals

- A prefix that combines `f` and `r`
- Raw strings that contain `"` on one line; use `r"""..."""`
- Joining lines with a backslash at the end of a line
- Line breaks inside the `{...}` of an f-string
- `b"..."` (#273) and character literals (#106)

## Escapes

`\xNN` takes exactly two hexadecimal digits up to `7f`. A `string` holds UTF-8
text in most programs, and `"\xe9"` could mean the byte or the character, so
larger values are an error that shows the `\u{e9}` form.

`\u{...}` takes 1 to 6 hexadecimal digits and gives the character in UTF-8.
Surrogates and values above `10FFFF` are errors.

## Multi-line strings

The literal ends at the first `"""` that is not escaped. Fewer quotes in a row
are part of the text.

When a line break directly follows the opening quotes, the text is a block:

1. That line break is dropped.
2. The margin is the longest run of spaces and tabs that starts every line. The
   line of the closing quotes counts. Other lines that hold only blanks do not
   count, and become empty.
3. The margin is removed from every line.

So text that ends with a line break has its closing quotes on a line of their
own, and moving them to the left keeps some indentation. Tabs and spaces are
different characters; nothing is expanded.

Blanks from escapes are text. The margin is found before the values of an
f-string are known, so a value with several lines is inserted as it is.

Text that starts on the opening line is kept exactly as written.

## Implementation

This is a change to the lexer alone. All forms share one loop, which records for
each character whether it was written as such or came from an escape. The margin
is removed from that list. The tokens are those of specs 18 and 34.
