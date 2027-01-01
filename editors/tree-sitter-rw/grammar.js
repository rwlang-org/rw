/**
 * @file The grammar of rw, https://github.com/rwlang-org/rw
 *
 * It follows docs/specs/02-syntax-and-types.md, and accepts a little more where
 * that makes the tree simpler: an editor shows the errors of `rwc` anyway.
 */

/// <reference types="tree-sitter-cli/dsl" />
// @ts-check

const PREC = {
  lambda: 1,
  conditional: 2,
  or: 3,
  and: 4,
  not: 5,
  compare: 6,
  bitor: 7,
  bitxor: 8,
  bitand: 9,
  shift: 10,
  sum: 11,
  product: 12,
  unary: 13,
  postfix: 14,
};

/** `rule`, one or more times, with commas between. */
const sep1 = (rule) => seq(rule, repeat(seq(",", rule)));
/** The same with an optional comma at the end. */
const list1 = (rule) => seq(sep1(rule), optional(","));

export default grammar({
  name: "rw",

  // The scanner gives these from the line breaks and the indentation.
  externals: ($) => [$._newline, $._indent, $._dedent],

  extras: ($) => [$.comment, /[\s\f]/],

  word: ($) => $.identifier,

  supertypes: ($) => [$.expression, $.pattern, $.type, $._statement, $._definition],

  rules: {
    module: ($) => seq(repeat(choice($.import, $.from_import)), repeat($._definition)),

    comment: (_) => token(seq("#", /[^\n]*/)),

    identifier: (_) => /[\p{L}_][\p{L}\p{Nd}_]*/,

    // Words with a meaning in one place are names everywhere else.
    _name: ($) => choice($.identifier, prec(-1, alias(choice("pub", "trait", "impl", "select", "pass", "self"), $.identifier))),

    // ---------- modules and definitions ----------
    import: ($) => seq("import", field("module", $.module_name), optional(seq("as", field("alias", $.identifier))), $._newline),

    from_import: ($) =>
      seq("from", field("module", $.module_name), "import", sep1(field("name", $.import_name)), $._newline),

    module_name: ($) => seq($.identifier, optional(seq(".", $.identifier))),

    import_name: ($) => seq(field("name", $.identifier), optional(seq("as", field("alias", $.identifier)))),

    _definition: ($) =>
      choice($.function, $.extern_function, $.type_alias, $.constant, $.class, $.enum, $.trait, $.impl),

    visibility: (_) => "pub",

    function: ($) =>
      seq(
        optional($.visibility),
        "def",
        field("name", $.identifier),
        optional(field("type_parameters", $.type_parameters)),
        field("parameters", $.parameters),
        "->",
        field("return_type", $.type),
        ":",
        field("body", $.block),
      ),

    extern_function: ($) =>
      seq(
        optional($.visibility),
        "extern",
        field("abi", $.string),
        "def",
        field("name", $.identifier),
        field("parameters", $.parameters),
        "->",
        field("return_type", $.type),
        optional(seq("as", field("symbol", $.string))),
        choice($._newline, seq(":", field("body", $.block))),
      ),

    type_parameters: ($) => seq("[", list1($.type_parameter), "]"),

    type_parameter: ($) =>
      seq(field("name", $.identifier), optional(seq(":", field("bound", seq($.type, repeat(seq("+", $.type))))))),

    parameters: ($) => seq("(", optional(list1(choice($.self_parameter, $.parameter))), ")"),

    self_parameter: (_) => "self",

    parameter: ($) =>
      seq(
        optional("*"),
        field("name", $.identifier),
        ":",
        field("type", $.type),
        optional(seq("=", field("default", $.expression))),
      ),

    type_alias: ($) =>
      seq(optional($.visibility), "type", field("name", $.identifier), "=", field("type", $.type), $._newline),

    constant: ($) =>
      seq(optional($.visibility), field("name", $._name), ":", field("type", $.type), "=", field("value", $.expression), $._newline),

    class: ($) =>
      seq(
        optional($.visibility),
        "class",
        field("name", $.identifier),
        optional(field("type_parameters", $.type_parameters)),
        ":",
        field("body", $.class_body),
      ),

    class_body: ($) =>
      seq($._newline, $._indent, repeat1(choice($.field, alias($.function, $.method), $.pass_statement)), $._dedent),

    field: ($) =>
      seq(
        field("name", $._name),
        ":",
        field("type", $.type),
        optional(seq("=", field("default", $.expression))),
        $._newline,
      ),

    enum: ($) =>
      seq(
        optional($.visibility),
        "enum",
        field("name", $.identifier),
        optional(field("type_parameters", $.type_parameters)),
        ":",
        field("body", $.enum_body),
      ),

    enum_body: ($) => seq($._newline, $._indent, repeat1($.variant), $._dedent),

    variant: ($) => seq(field("name", $._name), optional(seq("(", list1($.type), ")")), $._newline),

    trait: ($) => seq(optional($.visibility), "trait", field("name", $.identifier), ":", field("body", $.trait_body)),

    trait_body: ($) =>
      seq(
        $._newline,
        $._indent,
        repeat1(choice(alias($.function, $.method), $.method_signature, $.pass_statement)),
        $._dedent,
      ),

    method_signature: ($) =>
      seq(
        "def",
        field("name", $.identifier),
        field("parameters", $.parameters),
        "->",
        field("return_type", $.type),
        $._newline,
      ),

    impl: ($) =>
      seq("impl", field("trait", $.type), "for", field("type", $.type), ":", field("body", $.impl_body)),

    impl_body: ($) =>
      seq($._newline, $._indent, repeat1(choice(alias($.function, $.method), $.pass_statement)), $._dedent),

    // ---------- types ----------
    type: ($) => choice($.primitive_type, $._type_identifier, $.qualified_type, $.generic_type),

    primitive_type: (_) => choice("int", "float", "bool", "string", "Bytes", "void"),

    _type_identifier: ($) => alias($.identifier, $.type_identifier),

    qualified_type: ($) => seq(field("module", $.identifier), ".", field("name", $._type_identifier)),

    generic_type: ($) =>
      seq(
        field("name", choice($._type_identifier, $.qualified_type, alias(choice("List", "Option", "Result", "Future"), $.type_identifier))),
        field("arguments", $.type_arguments),
      ),

    type_arguments: ($) => seq("[", list1(choice($.type, $.parameter_types)), "]"),

    // The first argument of `Callable`.
    parameter_types: ($) => seq("[", optional(list1($.type)), "]"),

    // ---------- statements ----------
    block: ($) => seq($._newline, $._indent, repeat1($._statement), $._dedent),

    _statement: ($) =>
      choice(
        $.function,
        $.if_statement,
        $.while_statement,
        $.for_statement,
        $.match_statement,
        $.select_statement,
        $.with_statement,
        $.return_statement,
        $.assert_statement,
        $.defer_statement,
        $.break_statement,
        $.continue_statement,
        $.pass_statement,
        $.variable,
        $.assignment,
        $.compound_assignment,
        $.unpacking,
        $.expression_statement,
      ),

    _condition: ($) => choice($.expression, $.case_condition),

    case_condition: ($) => seq("case", field("pattern", $._patterns), "=", field("value", $.expression)),

    if_statement: ($) =>
      seq(
        "if",
        field("condition", $._condition),
        ":",
        field("consequence", $.block),
        repeat(field("alternative", $.elif_clause)),
        optional(field("alternative", $.else_clause)),
      ),

    elif_clause: ($) => seq("elif", field("condition", $._condition), ":", field("consequence", $.block)),

    else_clause: ($) => seq("else", ":", field("body", $.block)),

    while_statement: ($) => seq("while", field("condition", $._condition), ":", field("body", $.block)),

    for_statement: ($) => seq($._for_in, field("iterable", $.expression), ":", field("body", $.block)),

    _for_in: ($) => seq("for", sep1(field("variable", $._name)), "in"),

    with_statement: ($) =>
      seq("with", field("value", $.expression), optional(seq("as", field("name", $._name))), ":", field("body", $.block)),

    match_statement: ($) => $._match,

    _match: ($) =>
      seq("match", field("value", $.expression), ":", $._newline, $._indent, repeat1($.match_arm), $._dedent),

    match_arm: ($) =>
      seq(
        "case",
        field("pattern", $._patterns),
        ":",
        field(
          "body",
          choice(
            $.block,
            // In a `match` that gives a value.
            seq($._expressions, $._newline),
            $.return_statement,
            $.break_statement,
            $.continue_statement,
          ),
        ),
      ),

    select_statement: ($) => seq("select", ":", $._newline, $._indent, repeat1($.select_arm), $._dedent),

    select_arm: ($) =>
      seq(
        "case",
        field("operation", $.expression),
        optional(seq("as", field("name", $._name))),
        ":",
        field("body", $.block),
      ),

    return_statement: ($) => seq("return", choice($._newline, $._value)),

    assert_statement: ($) =>
      seq("assert", field("condition", $.expression), optional(seq(",", field("message", $.expression))), $._newline),

    defer_statement: ($) => seq("defer", $.expression, $._newline),

    break_statement: ($) => seq("break", $._newline),

    continue_statement: ($) => seq("continue", $._newline),

    pass_statement: ($) => seq("pass", $._newline),

    variable: ($) => seq(field("name", $._name), ":", field("type", $.type), "=", field("value", $._value)),

    assignment: ($) =>
      seq(field("left", choice($._name, $.field_access, $.index)), "=", field("right", $._value)),

    compound_assignment: ($) =>
      seq(
        field("left", choice($._name, $.field_access, $.index)),
        field("operator", choice("+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=")),
        field("right", $.expression),
        $._newline,
      ),

    unpacking: ($) =>
      seq(field("left", $._name), repeat1(seq(",", field("left", $._name))), "=", field("right", $._value)),

    expression_statement: ($) => seq($.expression, $._newline),

    // What can be after `=` and `return`.
    _value: ($) => choice(seq($._expressions, $._newline), alias($._match, $.match_expression)),

    _expressions: ($) => choice($.expression, $.expression_list),

    expression_list: ($) => seq($.expression, repeat1(seq(",", $.expression))),

    // ---------- patterns ----------
    _patterns: ($) => choice($.pattern, $.alternatives),

    alternatives: ($) => seq($.pattern, repeat1(seq("|", $.pattern))),

    pattern: ($) =>
      choice($.binding, $.tuple_pattern, $.variant_pattern, $.negative_integer, $.integer, $.string, $.true, $.false, $.none),

    binding: ($) => $._name,

    tuple_pattern: ($) => seq("(", list1($.pattern), ")"),

    variant_pattern: ($) =>
      choice(
        seq(field("name", alias(choice("Some", "Ok", "Err"), $.constructor)), $._subpatterns),
        seq(field("name", $.variant_name), optional($._subpatterns)),
      ),

    _subpatterns: ($) => seq("(", list1($.pattern), ")"),

    variant_name: ($) => seq($.identifier, repeat1(seq(".", $.identifier))),

    negative_integer: ($) => seq("-", $.integer),

    // ---------- expressions ----------
    expression: ($) => choice($.lambda, $.conditional, $._operand),

    // All but the two loosest ones.
    _operand: ($) =>
      choice(
        $._name,
        $.integer,
        $.float,
        $.string,
        $.bytes,
        $.format_string,
        $.true,
        $.false,
        $.none,
        $.unary,
        $.binary,
        $.spawn,
        $.await,
        $.try,
        $.call,
        $.index,
        $.slice,
        $.field_access,
        $.parenthesized,
        $.tuple,
        $.list,
        $.comprehension,
        $.dict,
      ),

    lambda: ($) =>
      prec(PREC.lambda, seq("lambda", optional(sep1(field("parameter", $._name))), ":", field("body", $.expression))),

    conditional: ($) =>
      prec.right(
        PREC.conditional,
        seq(field("consequence", $._operand), "if", field("condition", $._operand), "else", field("alternative", $.expression)),
      ),

    unary: ($) =>
      choice(
        prec(PREC.not, seq(field("operator", "not"), field("operand", $._operand))),
        prec(PREC.unary, seq(field("operator", choice("-", "~")), field("operand", $._operand))),
      ),

    spawn: ($) => prec(PREC.unary, seq("spawn", $._operand)),

    await: ($) => prec(PREC.unary, seq("await", $._operand)),

    binary: ($) =>
      choice(
        ...[
          [PREC.or, "or"],
          [PREC.and, "and"],
          [PREC.compare, choice("==", "!=", "<", "<=", ">", ">=", "in", seq("not", "in"))],
          [PREC.bitor, "|"],
          [PREC.bitxor, "^"],
          [PREC.bitand, "&"],
          [PREC.shift, choice("<<", ">>")],
          [PREC.sum, choice("+", "-")],
          [PREC.product, choice("*", "/", "%")],
        ].map(([level, operator]) =>
          prec.left(level, seq(field("left", $._operand), field("operator", operator), field("right", $._operand))),
        ),
      ),

    try: ($) => prec(PREC.postfix, seq($._operand, "?")),

    call: ($) =>
      prec(
        PREC.postfix,
        seq(
          field(
            "function",
            choice(
              $._operand,
              alias(choice("int", "float"), $.primitive_type),
              alias(choice("Some", "Ok", "Err"), $.constructor),
            ),
          ),
          field("arguments", $.arguments),
        ),
      ),

    arguments: ($) => seq("(", optional(list1(choice($.expression, $.keyword_argument, $.spread_argument))), ")"),

    keyword_argument: ($) => seq(field("name", $._name), "=", field("value", $.expression)),

    spread_argument: ($) => seq("*", $.expression),

    index: ($) => prec(PREC.postfix, seq(field("object", $._operand), "[", field("index", $.expression), "]")),

    slice: ($) =>
      prec(
        PREC.postfix,
        seq(
          field("object", $._operand),
          "[",
          optional(field("start", $.expression)),
          ":",
          optional(field("stop", $.expression)),
          "]",
        ),
      ),

    field_access: ($) =>
      prec(PREC.postfix, seq(field("object", $._operand), ".", field("field", $.identifier))),

    parenthesized: ($) => seq("(", $.expression, ")"),

    tuple: ($) => seq("(", $.expression, repeat1(seq(",", $.expression)), optional(","), ")"),

    list: ($) => seq("[", optional(list1($.expression)), "]"),

    comprehension: ($) =>
      seq(
        "[",
        field("element", $.expression),
        $._for_in,
        field("iterable", $._operand),
        optional(seq("if", field("condition", $._operand))),
        "]",
      ),

    dict: ($) => seq("{", optional(list1($.entry)), "}"),

    entry: ($) => seq(field("key", $.expression), ":", field("value", $.expression)),

    // ---------- literals ----------
    true: (_) => "true",
    false: (_) => "false",
    none: (_) => "None",

    integer: (_) => token(choice(/[0-9](_?[0-9])*/, /0[xX][0-9a-fA-F](_?[0-9a-fA-F])*/, /0[oO][0-7](_?[0-7])*/, /0[bB][01](_?[01])*/)),

    float: (_) =>
      token(
        choice(/[0-9](_?[0-9])*\.[0-9](_?[0-9])*([eE][+-]?[0-9](_?[0-9])*)?/, /[0-9](_?[0-9])*[eE][+-]?[0-9](_?[0-9])*/),
      ),

    string: ($) =>
      choice(
        seq('"', repeat(choice($._text, $.escape)), token.immediate('"')),
        seq('"""', repeat(choice($._long_text, $.escape)), token.immediate(prec(2, '"""'))),
        seq('r"', repeat(alias($._raw_text, "text")), token.immediate('"')),
        seq('r"""', repeat(alias($._long_raw_text, "text")), token.immediate(prec(2, '"""'))),
      ),

    bytes: ($) =>
      choice(
        seq('b"', repeat(choice($._text, $.escape)), token.immediate('"')),
        seq('b"""', repeat(choice($._long_text, $.escape)), token.immediate(prec(2, '"""'))),
      ),

    format_string: ($) =>
      choice(
        seq('f"', repeat(choice($._format_text, $.escape, $.interpolation)), token.immediate('"')),
        seq('f"""', repeat(choice($._long_format_text, $.escape, $.interpolation)), token.immediate(prec(2, '"""'))),
      ),

    interpolation: ($) =>
      seq(token.immediate("{"), field("value", $.expression), optional(seq(":", optional($.format_spec))), "}"),

    format_spec: (_) => token.immediate(/[^}"\n]+/),

    // `prec(1)`, or a `#` in a string would start a comment.
    _text: (_) => token.immediate(prec(1, /[^"\\\n]+/)),
    _long_text: (_) => token.immediate(prec(1, choice(/[^"\\]+/, '"', '""'))),
    _raw_text: (_) => token.immediate(prec(1, /[^"\n]+/)),
    _long_raw_text: (_) => token.immediate(prec(1, choice(/[^"]+/, '"', '""'))),
    _format_text: (_) => token.immediate(prec(1, /[^"\\\n{}]+/)),
    _long_format_text: (_) => token.immediate(prec(1, choice(/[^"\\{}]+/, '"', '""'))),
    escape: (_) => token.immediate(prec(1, choice(/\\x[0-9a-fA-F]{2}/, /\\u\{[0-9a-fA-F]{1,6}\}/, /\\[^xu\n]/, "{{", "}}"))),
  },
});
