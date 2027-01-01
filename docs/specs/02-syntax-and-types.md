# rw Syntax

The complete syntax of rw: how text becomes tokens, the grammar over those
tokens, operator precedence, and the rules the grammar does not express.
What programs *mean* is in the [language reference](../language.md).

`tests/test_grammar.py` reads the grammar below and compares it with the
parser on the examples, the standard library, and damaged programs, so this
document cannot drift from the implementation. A change of the syntax starts
here.

## Notation

EBNF, over tokens:

| Form | Meaning |
|---|---|
| `"def"` | the token written that way: a keyword, an operator, or an identifier with that name |
| `IDENT` | a class of tokens (upper case), see [Lexical structure](#lexical-structure) |
| `a b`, `a \| b` | a sequence, alternatives |
| `[ a ]`, `{ a }`, `( a )` | optional, zero or more, grouping |

## Lexical structure

The source is UTF-8. The lexer always takes the longest token. Blanks and tabs
between tokens mean nothing, except at the start of a line. In this section,
quoted text and the character classes stand for characters, not tokens:

```
IDENT    = ( letter | "_" ) { letter | digit | "_" }        # and not a keyword
INT      = decimal | "0x" hex | "0o" oct | "0b" bin         # the prefix in either case
decimal  = digits                                           # no leading zeros, except in 0, 00, ...
FLOAT    = digits "." digits [ exponent ] | digits exponent
exponent = ( "e" | "E" ) [ "+" | "-" ] digits
digits   = digit { [ "_" ] digit }                          # hex, oct, bin likewise
STRING   = [ "r" ] text
BYTES    = "b" text
FSTRING  = "f" text
text     = '"' chars on one line '"' | '"""' chars '"""'
```

- `letter` is any Unicode letter; `digit` is `0` to `9`.
- Escapes in `STRING` and `FSTRING`: `\n \t \r \\ \" \0`, `\xNN` up to `7f`, and
  `\u{N...}` with 1 to 6 hexadecimal digits. `BYTES` takes ASCII characters,
  `\xNN` up to `ff`, and no `\u`. `r"..."` has no escapes. Any other `\` is an error.
- A triple-quoted text that starts on the line after the opening quotes loses
  that line break and the common indentation (spec 93).
- `FSTRING` contains `{ expr }` or `{ expr : format }`; `{{` and `}}` stand for
  braces. A placeholder stays on one line (specs 34 and 92).
- A comment is `#` to the end of the line.

### Keywords

```
def return if elif else while for in break continue match case
assert with defer lambda and or not true false
spawn await class enum type import from as extern
void int float bool string Bytes List Option Result Future
Some None Ok Err
```

`pub`, `trait`, `impl`, `select`, `pass`, `self`, `tuple`, `Tuple`, `Dict`, `Channel`,
`Callable`, `ptr`, `chan_recv`, `chan_send`, `timeout`, and `_` are identifiers
that the grammar treats specially in one place each. So is `range`, by one of the
[rules outside the grammar](#rules-outside-the-grammar).

### Operators and punctuation

```
+  -  *  /  %  &  |  ^  ~  <<  >>
== !=  <  <=  >  >=
=  +=  -=  *=  /=  %=  &=  |=  ^=  <<=  >>=
(  )  [  ]  {  }  ,  :  .  ->  ?
```

### Lines and indentation

- The end of a line gives `NEWLINE`. Blank lines and lines with only a comment
  give no tokens at all.
- Inside `()`, `[]`, and `{}`, line breaks and indentation are ignored
  (spec 85). There is no `\` line continuation.
- A line that starts deeper than the one before gives `INDENT` first. A line
  that starts less deep gives a `DEDENT` for every level it leaves, and must
  then line up with an enclosing level. The end of the file closes all levels.
- The depth is the number of blanks or tabs. Using both in the indentation of
  one line is an error.

## Grammar

### Modules and definitions

```ebnf
module        = { import } { definition } EOF ;
import        = "import" module_name [ "as" IDENT ] NEWLINE
              | "from" module_name "import" import_name { "," import_name } NEWLINE ;
module_name   = IDENT [ "." IDENT ] ;
import_name   = IDENT [ "as" IDENT ] ;

definition    = [ "pub" ] ( function | extern | type_alias | constant | class | enum | trait ) | impl ;
function      = "def" IDENT [ type_params ] "(" [ params ] ")" "->" type ":" block ;
type_params   = "[" type_param { "," type_param } [ "," ] "]" ;
type_param    = IDENT [ ":" trait_name { "+" trait_name } ] ;
params        = param { "," param } [ "," ] ;
param         = [ "*" ] IDENT ":" type [ "=" expr ] ;
extern        = "extern" STRING "def" IDENT "(" [ params ] ")" "->" type [ "as" STRING ] ( NEWLINE | ":" block ) ;
type_alias    = "type" IDENT "=" type NEWLINE ;
constant      = IDENT ":" type "=" expr NEWLINE ;

class         = "class" IDENT [ type_params ] ":" NEWLINE INDENT class_item { class_item } DEDENT ;
class_item    = field | method | pass ;
field         = IDENT ":" type [ "=" expr ] NEWLINE ;
method        = "def" IDENT "(" [ method_params ] ")" "->" type ":" block ;
method_params = "self" { "," param } [ "," ] | params ;

enum          = "enum" IDENT [ type_params ] ":" NEWLINE INDENT variant { variant } DEDENT ;
variant       = IDENT [ "(" type { "," type } [ "," ] ")" ] NEWLINE ;

trait         = "trait" IDENT ":" NEWLINE INDENT trait_item { trait_item } DEDENT ;
trait_item    = signature ( NEWLINE | ":" block ) | pass ;
signature     = "def" IDENT "(" "self" { "," IDENT ":" type } [ "," ] ")" "->" type ;
impl          = "impl" trait_name "for" type ":" NEWLINE INDENT impl_item { impl_item } DEDENT ;
impl_item     = signature ":" block | pass ;
trait_name    = IDENT [ "." IDENT ] ;
```

### Types

```ebnf
type          = "int" | "float" | "bool" | "string" | "Bytes" | "void"
              | ( "List" | "Option" | "Future" | "Channel" | "ptr" ) "[" type "]"
              | ( "Result" | "Dict" ) "[" type "," type [ "," ] "]"
              | ( "tuple" | "Tuple" ) "[" type "," type { "," type } [ "," ] "]"
              | "Callable" "[" "[" [ type { "," type } [ "," ] ] "]" "," type [ "," ] "]"
              | IDENT [ "." IDENT ] [ type_args ] ;
type_args     = "[" type { "," type } [ "," ] "]" ;
```

### Statements

```ebnf
block         = NEWLINE INDENT statement { statement } DEDENT ;
statement     = function | if | while | for | match | select | with
              | return | assert | defer | break | continue | pass
              | variable | assignment | unpacking | call ;

if            = "if" condition ":" block { "elif" condition ":" block } [ "else" ":" block ] ;
while         = "while" condition ":" block ;
condition     = expr | "case" pattern "=" expr ;
for           = "for" names "in" expr ":" block ;
names         = IDENT { "," IDENT } ;
with          = "with" expr [ "as" IDENT ] ":" block ;

match         = "match" expr ":" NEWLINE INDENT match_arm { match_arm } DEDENT ;
match_arm     = "case" pattern ":" block ;
select        = "select" ":" NEWLINE INDENT select_arm { select_arm } DEDENT ;
select_arm    = "case" select_case ":" block ;
select_case   = "chan_recv" "(" expr ")" [ "as" IDENT ]
              | "chan_send" "(" expr "," expr ")"
              | "timeout" "(" expr ")"
              | "_" ;

return        = "return" ( [ exprs ] NEWLINE | match_value ) ;
assert        = "assert" expr [ "," expr ] NEWLINE ;
defer         = "defer" expr NEWLINE ;
break         = "break" NEWLINE ;
continue      = "continue" NEWLINE ;
pass          = "pass" NEWLINE ;

variable      = IDENT ":" type "=" value ;
assignment    = postfix ( "=" value | compound_op expr NEWLINE ) ;
compound_op   = "+=" | "-=" | "*=" | "/=" | "%=" | "&=" | "|=" | "^=" | "<<=" | ">>=" ;
unpacking     = IDENT "," names "=" exprs NEWLINE ;
call          = expr NEWLINE ;
exprs         = expr { "," expr } ;

value         = expr NEWLINE | match_value ;
match_value   = "match" expr ":" NEWLINE INDENT value_arm { value_arm } DEDENT ;
value_arm     = "case" pattern ":" ( exprs NEWLINE | return | break | continue | block ) ;
```

### Patterns

```ebnf
pattern       = IDENT
              | tuple_pattern { "|" tuple_pattern }
              | value_pattern { "|" value_pattern } ;
subpattern    = IDENT | tuple_pattern | value_pattern ;
tuple_pattern = "(" subpattern "," subpattern { "," subpattern } [ "," ] ")" ;
value_pattern = [ "-" ] INT | STRING | "true" | "false"
              | IDENT "." IDENT { "." IDENT } [ "(" subpattern { "," subpattern } [ "," ] ")" ]
              | "None"
              | ( "Some" | "Ok" | "Err" ) "(" subpattern [ "," ] ")" ;
```

A pattern that is just a name binds it; `_` matches anything.

### Expressions

```ebnf
expr          = lambda | ternary ;
lambda        = "lambda" [ names ] ":" expr ;
ternary       = or [ "if" or "else" ternary ] ;
or            = and { "or" and } ;
and           = not { "and" not } ;
not           = "not" not | comparison ;
comparison    = bit_or [ compare_op bit_or ] ;
compare_op    = "==" | "!=" | "<" | "<=" | ">" | ">=" | "in" | "not" "in" ;
bit_or        = bit_xor { "|" bit_xor } ;
bit_xor       = bit_and { "^" bit_and } ;
bit_and       = shift { "&" shift } ;
shift         = sum { ( "<<" | ">>" ) sum } ;
sum           = product { ( "+" | "-" ) product } ;
product       = unary { ( "*" | "/" | "%" ) unary } ;
unary         = ( "-" | "~" | "await" ) unary
              | "spawn" postfix
              | ( "Some" | "Ok" | "Err" ) "(" expr ")"
              | "None"
              | postfix ;
postfix       = atom { "(" [ args ] ")" | "[" expr "]" | "[" [ expr ] ":" [ expr ] "]" | "." IDENT | "?" } ;
args          = arg { "," arg } [ "," ] ;
arg           = [ IDENT "=" | "*" ] expr ;

atom          = IDENT | INT | FLOAT | STRING | BYTES | FSTRING | "true" | "false"
              | ( "int" | "float" ) "(" [ args ] ")"
              | "(" expr ")"
              | "(" expr "," expr { "," expr } [ "," ] ")"
              | "[" [ expr { "," expr } [ "," ] ] "]"
              | "[" expr "for" names "in" or [ "if" or ] "]"
              | "{" [ entry { "," entry } [ "," ] ] "}" ;
entry         = expr ":" expr ;
```

## Operator precedence

From loosest to tightest. The grammar above says the same.

| Level | Operators | Associativity |
|---|---|---|
| 1 | `lambda ...: ...` | — |
| 2 | `a if cond else b` | right |
| 3 | `or` | left |
| 4 | `and` | left |
| 5 | `not` | prefix |
| 6 | `==` `!=` `<` `<=` `>` `>=` `in` `not in` | none: `a < b < c` is an error |
| 7 | `\|` | left |
| 8 | `^` | left |
| 9 | `&` | left |
| 10 | `<<` `>>` | left |
| 11 | `+` `-` | left |
| 12 | `*` `/` `%` | left |
| 13 | unary `-` `~`, `await`, `spawn` | prefix |
| 14 | `f(...)`, `x[i]`, `x[a:b]`, `x.f`, `x?` | left |

These are Python's levels, except that `await` is as tight as unary `-`.

## Rules outside the grammar

The parser also rejects these. They depend on more than the shape of the text,
or have a clearer error message this way.

- A parameter or field without a default cannot follow one with a default. A
  nested `def` and an `extern` function take no defaults.
- Only the last parameter can have a `*`, and it takes no default. A nested `def`, a
  method of a trait, and an `extern` function cannot have one.
- The ABIs are `extern "c"` and `extern "asm"`. With a block, an `extern "c"`
  function is defined here for C to call (spec 130). An `extern "asm"` function
  has no `as`, and always a block, of string literals only (spec 132).
- `Some`, `None`, `Ok`, and `Err` as an expression take no postfix: write
  `(Some(1))?`.
- The left side of an assignment is a name, a field `x.f`, or an index `x[i]`,
  without parentheses around it. With a compound operator such as `+=`, it is
  a path of names, fields, and indexes whose indexes are literals or such
  paths, because it is evaluated twice.
- `spawn` and `defer` take a call.
- In a call, a keyword argument cannot come before a positional one.
- After `in` of a `for` or a comprehension, `range(` starts a range: `range`
  with 1 to 3 plain arguments and nothing after the `)`, and with one variable.
- An enum cannot have the same variant twice.
- A `match` in which every arm is a plain `Some(x)`, `None`, `Ok(x)`, or `Err(x)`
  has exactly the two arms of an `Option` or of a `Result`.
- A `select` has at least one `chan_recv` or `chan_send`, at most one
  `timeout`, and `_` only as the last arm and not together with `timeout`.
- `Channel[`, `Dict[`, `tuple[`, `Tuple[`, `Callable[`, and `ptr[` in a type always
  start the built-in type, never a generic class or enum with that name.
- `self` as the first word of a method's parameters is always the receiver, so
  it takes no type.
- Nesting is limited to a few hundred levels.
