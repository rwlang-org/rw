; For Neovim (nvim-treesitter).
[
  (function) (method) (class) (enum) (trait) (impl)
  (if_statement) (elif_clause) (else_clause) (while_statement) (for_statement)
  (match_statement) (match_expression) (match_arm) (select_statement) (select_arm) (with_statement)
  (arguments) (parameters) (list) (tuple) (dict) (comprehension) (parenthesized)
] @indent.begin

[")" "]" "}" (elif_clause) (else_clause)] @indent.branch
[(return_statement) (break_statement) (continue_statement) (pass_statement)] @indent.dedent
