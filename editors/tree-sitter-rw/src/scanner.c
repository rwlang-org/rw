// The line breaks and the indentation of rw: NEWLINE, INDENT, and DEDENT.
//
// All three tokens are empty. The scanner only looks at what comes next, so that
// comments stay in the tree. In brackets, the grammar asks for none of them, and
// line breaks are just blanks.

#include "tree_sitter/alloc.h"
#include "tree_sitter/array.h"
#include "tree_sitter/parser.h"

enum Token { NEWLINE, INDENT, DEDENT };

typedef struct {
  Array(uint16_t) indents;
} Scanner;

static inline void skip(TSLexer *lexer) { lexer->advance(lexer, true); }

bool tree_sitter_rw_external_scanner_scan(void *payload, TSLexer *lexer, const bool *valid) {
  Scanner *scanner = payload;
  if (!valid[NEWLINE] && !valid[INDENT] && !valid[DEDENT]) return false;
  lexer->mark_end(lexer);

  bool end_of_line = false;
  uint32_t indent = 0;
  int32_t comment_indent = -1;  // of the first comment on a line of its own
  for (;;) {
    if (lexer->eof(lexer)) {
      end_of_line = true;
      indent = 0;
      break;
    }
    if (lexer->lookahead == '\n') {
      end_of_line = true;
      indent = 0;
    } else if (lexer->lookahead == ' ' || lexer->lookahead == '\t') {
      indent++;
    } else if (lexer->lookahead == '#') {
      if (!end_of_line) return false;  // the comment comes first
      if (comment_indent < 0) comment_indent = (int32_t)indent;
      while (!lexer->eof(lexer) && lexer->lookahead != '\n') skip(lexer);
      continue;
    } else if (lexer->lookahead != '\r' && lexer->lookahead != '\f') {
      break;
    }
    skip(lexer);
  }
  if (!end_of_line) return false;

  uint16_t current = *array_back(&scanner->indents);
  if (valid[INDENT] && !valid[DEDENT] && indent > current) {
    array_push(&scanner->indents, (uint16_t)indent);
    lexer->result_symbol = INDENT;
    return true;
  }
  // A comment as deep as the block is still a part of it.
  if (valid[DEDENT] && indent < current && comment_indent < (int32_t)current) {
    (void)array_pop(&scanner->indents);
    lexer->result_symbol = DEDENT;
    return true;
  }
  if (valid[NEWLINE]) {
    lexer->result_symbol = NEWLINE;
    return true;
  }
  return false;
}

unsigned tree_sitter_rw_external_scanner_serialize(void *payload, char *buffer) {
  Scanner *scanner = payload;
  unsigned size = 0;
  // The first is always 0.
  for (uint32_t i = 1; i < scanner->indents.size && size + 2 <= TREE_SITTER_SERIALIZATION_BUFFER_SIZE; i++) {
    uint16_t indent = *array_get(&scanner->indents, i);
    buffer[size++] = (char)(indent & 0xff);
    buffer[size++] = (char)(indent >> 8);
  }
  return size;
}

void tree_sitter_rw_external_scanner_deserialize(void *payload, const char *buffer, unsigned length) {
  Scanner *scanner = payload;
  array_clear(&scanner->indents);
  array_push(&scanner->indents, 0);
  for (unsigned i = 0; i + 1 < length; i += 2) {
    array_push(&scanner->indents, (uint16_t)((uint8_t)buffer[i] | (uint8_t)buffer[i + 1] << 8));
  }
}

void *tree_sitter_rw_external_scanner_create(void) {
  Scanner *scanner = ts_calloc(1, sizeof(Scanner));
  array_init(&scanner->indents);
  array_push(&scanner->indents, 0);
  return scanner;
}

void tree_sitter_rw_external_scanner_destroy(void *payload) {
  Scanner *scanner = payload;
  array_delete(&scanner->indents);
  ts_free(scanner);
}
