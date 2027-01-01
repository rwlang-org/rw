; A later pattern wins over an earlier one.

(identifier) @variable

; ---------- names ----------
(call function: (identifier) @function.call)
(call function: (field_access field: (identifier) @function.method.call))
(field_access field: (identifier) @property)
(keyword_argument name: (identifier) @variable.parameter)
(lambda parameter: (identifier) @variable.parameter)
(parameter name: (identifier) @variable.parameter)
(self_parameter) @variable.builtin
((identifier) @variable.builtin (#eq? @variable.builtin "self"))

(function name: (identifier) @function)
(extern_function name: (identifier) @function)
(method name: (identifier) @function.method)
(method_signature name: (identifier) @function.method)
(field name: (identifier) @property)

(constant name: (identifier) @constant)
((identifier) @constant (#match? @constant "^[A-Z][A-Z0-9_]+$"))

((call function: (identifier) @function.builtin)
  (#match? @function.builtin "^(print|len|str|range|assert_eq|panic|unwrap|expect|unwrap_or|map_err|enumerate|zip|sleep|chan_new|chan_send|chan_recv|chan_close|list_push|str_(find|slice|split|join|strip|replace|to_int|from_int|to_float))$"))

; ---------- types ----------
(type_identifier) @type
(primitive_type) @type.builtin
((type_identifier) @type.builtin
  (#match? @type.builtin "^(List|Option|Result|Future|Dict|Channel|Callable|tuple|Tuple|ptr|Mutex|RWLock|CondVar|Never|[iu](8|16|32|64|size))$"))
(class name: (identifier) @type)
(enum name: (identifier) @type)
(trait name: (identifier) @type)
(type_alias name: (identifier) @type)
(type_parameter name: (identifier) @type)
; A name with a capital is a class or an enum.
((call function: (identifier) @constructor) (#match? @constructor "^[A-Z]"))
((field_access object: (identifier) @type) (#match? @type "^[A-Z]"))
(variant name: (identifier) @constant)
(variant_name (identifier) @constant .)
(constructor) @constructor

(module_name (identifier) @module)
(import alias: (identifier) @module)
(qualified_type module: (identifier) @module)

; ---------- literals ----------
(comment) @comment
[(string) (bytes) (format_string)] @string
(escape) @string.escape
(format_spec) @string.special
(interpolation ["{" "}"] @punctuation.special)
(integer) @number
(float) @number.float
[(true) (false)] @boolean
(none) @constant.builtin

; ---------- words and signs ----------
[
  "as" "assert" "class" "defer" "enum" "extern" "impl" "lambda" "trait" "type" "with"
  (visibility)
  (pass_statement)
] @keyword

"def" @keyword.function
"return" @keyword.return
["and" "in" "not" "or"] @keyword.operator
["import" "from"] @keyword.import
["for" "while" (break_statement) (continue_statement)] @keyword.repeat
["if" "elif" "else" "match" "case" "select"] @keyword.conditional
["spawn" "await"] @keyword.coroutine

[
  "+" "-" "*" "/" "%" "&" "|" "^" "~" "<<" ">>"
  "==" "!=" "<" "<=" ">" ">="
  "=" "+=" "-=" "*=" "/=" "%=" "&=" "|=" "^=" "<<=" ">>="
  "->" "?"
] @operator

["(" ")" "[" "]" "{" "}"] @punctuation.bracket
["," ":" "."] @punctuation.delimiter
