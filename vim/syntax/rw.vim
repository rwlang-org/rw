" Vim syntax file
" Language:     rw
" Maintainer:   rw project
" Description:  Syntax highlighting for the rw language.
"               Neovim can do better with editors/tree-sitter-rw.

if exists("b:current_syntax")
    finish
endif

syntax case match

" ---------------------------------------------------------------------
" Names. First, so that what follows wins.
" ---------------------------------------------------------------------
syntax match rwFunctionCall "\<\h\w*\>\ze("
syntax match rwTypeName     "\<\u\w*\>"
syntax match rwConstant     "\<\u[A-Z0-9_]\+\>"

" ---------------------------------------------------------------------
" Keywords
" ---------------------------------------------------------------------
syntax keyword rwKeyword     return match case assert with defer lambda as
syntax keyword rwConditional if elif else
syntax keyword rwRepeat      while for break continue
syntax keyword rwInclude     import from
syntax keyword rwStorage     extern
syntax keyword rwBoolean     true false
syntax keyword rwNone        None
syntax keyword rwOperator    and or not in
syntax keyword rwAsync       spawn await
syntax keyword rwSelf        self

" Words that are names everywhere else.
syntax match rwKeyword "^\s*\zsselect\ze\s*:"
syntax match rwKeyword "^\s*\zspass\ze\s*\%(#.*\)\?$"
syntax match rwStorage "^pub\ze\s\+\h"

" ---------------------------------------------------------------------
" Definitions
" ---------------------------------------------------------------------
syntax keyword rwDefine  def nextgroup=rwFunctionName skipwhite
syntax keyword rwDefine  class enum type nextgroup=rwTypeName skipwhite
syntax match   rwDefine  "\%(^pub\s\+\)\@<=trait\ze\s\+\h" nextgroup=rwTypeName skipwhite
syntax match   rwDefine  "^\%(trait\|impl\)\ze\s\+\h" nextgroup=rwTypeName skipwhite
syntax match   rwFunctionName "\h\w*" contained

" ---------------------------------------------------------------------
" Types and builtins
" ---------------------------------------------------------------------
syntax keyword rwType    int float bool string void Bytes Never Self Mutex RWLock CondVar
syntax keyword rwType    i8 i16 i32 i64 isize u8 u16 u32 u64 usize
syntax match   rwType    "\<\%(List\|Option\|Result\|Future\|Dict\|Channel\|Callable\|[tT]uple\|ptr\)\>\ze\["
syntax match   rwBuiltin "\<\%(Some\|Ok\|Err\)\>\ze("
syntax match   rwBuiltin "\.\@1<!\<\%(print\|len\|str\|range\|enumerate\|zip\|assert_eq\|panic\|unwrap\|expect\|unwrap_or\|map_err\|sleep\)\>\ze("

" ---------------------------------------------------------------------
" Numbers
" ---------------------------------------------------------------------
syntax match rwInteger "\<\d[0-9_]*\>"
syntax match rwInteger "\<0[xX][0-9a-fA-F_]\+\>"
syntax match rwInteger "\<0[oO][0-7_]\+\>"
syntax match rwInteger "\<0[bB][01_]\+\>"
syntax match rwFloat   "\<\d[0-9_]*\.\d[0-9_]*\%([eE][+-]\?\d\+\)\?\>"
syntax match rwFloat   "\<\d[0-9_]*[eE][+-]\?\d\+\>"

" ---------------------------------------------------------------------
" Operators
" ---------------------------------------------------------------------
syntax match rwOperatorSym "[-+*/%&|^~<>=!?]"
syntax match rwArrow       "->"

" ---------------------------------------------------------------------
" Strings: "...", r"...", b"...", f"...", and the same with three quotes
" ---------------------------------------------------------------------
syntax match  rwStringEscape "\\[ntr\\"0]" contained
syntax match  rwStringEscape "\\x\x\x" contained
syntax match  rwStringEscape "\\u{\x\{1,6}}" contained
syntax match  rwFormatBrace  "{{\|}}" contained
syntax region rwPlaceholder  matchgroup=rwDelimiter start="{" end="}" contained oneline contains=TOP
syntax region rwString start=+b\?"+      skip=+\\.+ end=+"+ oneline contains=rwStringEscape
syntax region rwString start=+b\?"""+    skip=+\\.+ end=+"""+ contains=rwStringEscape
syntax region rwString start=+\<r"+      end=+"+ oneline
syntax region rwString start=+\<r"""+    end=+"""+
syntax region rwString start=+\<f"+      skip=+\\.+ end=+"+ oneline contains=rwStringEscape,rwPlaceholder,rwFormatBrace
syntax region rwString start=+\<f"""+    skip=+\\.+ end=+"""+ contains=rwStringEscape,rwPlaceholder,rwFormatBrace
syntax match  rwFormatBrace  "{{\|}}" contained

" ---------------------------------------------------------------------
" Comments
" ---------------------------------------------------------------------
syntax match   rwComment "#.*$" contains=rwTodo,@Spell
syntax keyword rwTodo    TODO FIXME XXX NOTE contained

" A string of three quotes can start far above the window.
syntax sync minlines=200

highlight default link rwComment       Comment
highlight default link rwTodo          Todo
highlight default link rwString        String
highlight default link rwStringEscape  SpecialChar
highlight default link rwFormatBrace   SpecialChar
highlight default link rwDelimiter     Delimiter
highlight default link rwInteger       Number
highlight default link rwFloat         Float
highlight default link rwBoolean       Boolean
highlight default link rwNone          Constant
highlight default link rwConstant      Constant
highlight default link rwKeyword       Keyword
highlight default link rwConditional   Conditional
highlight default link rwRepeat        Repeat
highlight default link rwInclude       Include
highlight default link rwStorage       StorageClass
highlight default link rwDefine        Keyword
highlight default link rwOperator      Keyword
highlight default link rwOperatorSym   Operator
highlight default link rwArrow         Operator
highlight default link rwAsync         Statement
highlight default link rwSelf          Identifier
highlight default link rwBuiltin       Function
highlight default link rwType          Type
highlight default link rwTypeName      Type
highlight default link rwFunctionName  Function
highlight default link rwFunctionCall  Function

let b:current_syntax = "rw"
