# rw 言語リファレンス

rw は、Python 風の表面構文を持つ静的型付きのコンパイル言語です。コンパイラ
`rwc`（Python 製）が rw のソースを LLVM IR に変換し、clang が C ランタイム
`librw.a` と Boehm GC をリンクしてネイティブ実行ファイルを作ります。

このドキュメントは言語全体のリファレンスです。記述の根拠はコンパイラの実装
（`rwc/lexer.py`、`rwc/parser.py`、`rwc/desugar.py`、`rwc/sema.py`、
`rwc/loader.py`、`rwc/cli.py`）です。設計の経緯は `docs/specs/` の各仕様書に
あり、各節の末尾に「詳細: spec NN」として示します。仕様書と実装が食い違う
場合は、このドキュメントは実装に従っています。

英語版は [../language.md](../language.md) にあります。

## 目次

1. [概要](#1-概要)
2. [字句構造](#2-字句構造)
3. [型](#3-型)
4. [宣言と文](#4-宣言と文)
5. [式と演算子](#5-式と演算子)
6. [並行処理](#6-並行処理)
7. [モジュールと import](#7-モジュールと-import)
8. [組み込み関数リファレンス](#8-組み込み関数リファレンス)
9. [エラーと実行時チェック](#9-エラーと実行時チェック)
10. [仕様書の索引](#10-仕様書の索引)

---

## 1. 概要

### 1.1 プログラムの構造

rw のプログラムは 1 つ以上のモジュール（`.rw` ファイル）からなります。
コンパイラに渡すファイルをエントリモジュールと呼び、エントリモジュールは
`def main() -> int` を定義しなければなりません。`main` は引数を取らず、
戻り値がプロセスの終了ステータスになります（OS が下位 8 ビットに切り詰める
ので、`return 300` の終了ステータスは 44 です）。

```rw
def main() -> int:
    print("hello, rw")
    return 0
```

モジュールのトップレベルに書けるのは次の 9 種類だけです。`import` は他の
すべてより前に置きます。

| 要素 | 例 |
|---|---|
| import | `import json`, `from path import join` |
| 定数 | `MAX: int = 10` |
| 型エイリアス | `type Score = Dict[string, int]` |
| レコード | `class Point:` |
| 列挙型 | `enum Color:` |
| trait | `trait Shape:`（[4.18](#418-trait)） |
| trait の実装 | `impl Shape for Circle:` |
| 関数 | `def add(a: int, b: int) -> int:` |
| C の関数 | `extern "c" def abs(n: i32) -> i32` |

トップレベルに文（代入や式）は書けません。可変のグローバル変数はありません。

### 1.2 コンパイルと実行

`rwc` のサブコマンドは次のとおりです（リポジトリでは `uv run rwc ...` で
起動します）。

| コマンド | 説明 |
|---|---|
| `rwc build FILE [-o OUT] [-O N] [-g] [--incremental] [--unchecked] [-W no-RULE] [--warn-as-error] [-l LIB] [-L DIR]` | 実行ファイルを作る。`-o` を省略すると `FILE` から拡張子を除いたパス。`-l` / `-L` で C ライブラリをリンクする（[4.16](#416-c-の呼び出しextern-c)）。`-g` を付けると lldb と gdb 用のデバッグ情報を入れ、既定のレベルを `-O0` にする（[spec 120](../specs/120-debug-information.md)） |
| `rwc build --freestanding FILE [--target TRIPLE] [-o OUT]` | カーネルなどのために、OS を必要としないオブジェクトファイルを作る（[4.16](#416-c-の呼び出しextern-c)）。`-o` を省略すると `FILE` の拡張子を `.o` にしたパス |
| `rwc run FILE [-O N] [--incremental] [--unchecked] [-W no-RULE] [--warn-as-error] [-l LIB] [-L DIR]` | 一時ディレクトリでビルドして実行し、その終了ステータスを返す。プログラムへ引数は渡せない |
| `rwc check [-q] [-W no-RULE] [--warn-as-error] PATH...` | 型検査だけを行う。IR 生成もリンクもしない。ディレクトリを渡すと、その下のすべての `.rw` ファイルが対象になる。`main` のないファイルはライブラリとして検査する。ディレクトリのモジュール（[7.3](#73-複数ファイルのモジュール)）のファイルはまとめて検査する。成功したファイルごとに `FILE: ok` を表示（`-q` で抑止）。1 つでも失敗すれば終了ステータス 1 |
| `rwc lint [-W no-RULE] PATH...` | 型検査に加えて、間違いの可能性が高い箇所を報告する。下の警告のほか、使っていない import と関数、実行されないコード、別の名前を隠す変数を見つける。`--rules` でルールの一覧を表示する。1 つでも見つかれば終了ステータス 1（[spec 119](../specs/119-rwc-lint.md)） |
| `rwc fmt [--check] PATH...` | ファイルと、ディレクトリ内の `.rw` ファイルをその場で整形する。`--check` は書き込まずに差分を表示し、整形されていないファイルがあれば終了ステータス 1 を返す。`-` は標準入力を整形して標準出力に書く（[spec 104](../specs/104-rwc-fmt.md)） |
| `rwc repl [-l LIB] [-L DIR]` | rw を 1 行ずつ実行する。式を入力すると値を表示し、文と定義も入力できる。変数と定義は、エラーの後も Ctrl-D で終わるまで残る。コマンドの一覧は `:help` で表示する（[spec 124](../specs/124-repl.md)） |
| `rwc doc [PATH...] [-o DIR] [--format html\|markdown]` | `PATH`（省略時は `.`）にあるモジュールのリファレンスを `DIR`（省略時は `doc`）に書き出す。定義と、その上のコメントから作る（[spec 125](../specs/125-rwc-doc.md)） |
| `rwc lsp` | 言語サーバーを起動する。エディタに、診断、ホバー、定義へのジャンプ、参照の検索、名前の変更、補完、整形を提供する。エディタが起動し、標準入出力でやり取りする（[spec 121](../specs/121-language-server.md)） |
| `rwc add URL [--tag TAG \| --rev COMMIT] [--name NAME]` | git リポジトリへの依存を `rw.toml` に加えて取得する。既定は最新の `X.Y.Z` タグ、なければ現在のコミット（[spec 107](../specs/107-git-dependencies.md)） |
| `rwc remove NAME` | `rw.toml` から依存を取り除く |
| `rwc fetch [--locked]` | 依存を取得し、`rw.lock` を更新する。`--locked` は、`rw.lock` が変わるなら失敗する。ほかのコマンドはネットワークを使わない |
| `rwc test [PATH...] [-k SUBSTR] [--timeout SEC] [-v] [-l LIB] [-L DIR]` | `test_*.rw` / `*_test.rw` 内の `test_*` 関数を実行する（[9.4](#94-テストrwc-test-と-assert_eq)） |
| `rwc watch [--interval SEC] [-O N] [--unchecked] [-l LIB] [-L DIR] [-W no-RULE] [--warn-as-error] FILE [-- ARGS...]` | `FILE` をビルドして実行し、import できるファイル（[7.2](#72-探索パス)）が変わるたびに停止・再ビルド・再実行する。ビルドエラーは表示して次の変更を待つ。Ctrl-C で終了（[spec 72](../specs/72-rwc-watch.md)） |
| `rwc emit-ir FILE [--unchecked]` | 生成した LLVM IR を標準出力に書く |
| `rwc emit-ast FILE` | エントリモジュールの AST を表示する |
| `rwc --version` | バージョンを表示する |

オプション:

- `-O N`（`-O0` ～ `-O3`）: clang に渡す LLVM の最適化レベル。省略時は
  環境変数 `RW_OPT_LEVEL`、それもなければ 2 です。範囲外の値はエラーです。
  `build` と `run` だけが受け付けます。
- `--incremental`: 変更の影響を受けるモジュールだけをコンパイルし、残りは
  `~/.cache/rw/build` のキャッシュを使います。モジュールをまたぐインライン展開は
  行われません（[spec 126](../specs/126-incremental-builds.md)）。`build` と `run` が
  受け付けます。`watch` は常にこの方法でビルドします。
- `--unchecked`: 整数除算の実行時チェック（[9.2](#92-実行時チェック)）を
  省きます。`build`、`run`、`emit-ir` が受け付けます。
- `-W no-RULE` / `-W RULE`: 警告ルールを無効化、または再び有効化します。
  ルールは `unused-variable`（一度も読まれないローカル変数。`_` で始まる
  名前は対象外）と `non-exhaustive-match`（どの腕にも一致しない値がある
  値 `match`）の 2 つです。`build`、`run`、`check`、`watch` が受け付けます。
- `--warn-as-error`: 警告をエラーとして報告し、失敗させます。`build`、
  `run`、`check`、`watch` が受け付けます。

警告（`warning[RULE]: ...`）ではビルドは止まりません。
エラーは、ファイル名・行・桁・キャレット付きの診断として表示されます。二重定義の
もう一方の定義など、関係する場所も `---` と説明付きで示します
（[spec 118](../specs/118-diagnostic-labels.md)）。端末では色が付きます。
型検査は見つけたエラーを最大 20 件までまとめて報告します。構文エラーでは
その場で止まります。名前の綴り間違いには `help: did you mean ...?`、型の
不一致には `float(...)` などの変換方法が添えられます。

C ランタイム `runtime/librw.a` がなければ、初回のビルド時に `make -C runtime`
で作ります。リンクには `clang`（なければ `cc`）と Boehm GC が必要です。

詳細: [spec 48](../specs/48-rwc-check.md)、[spec 49](../specs/49-did-you-mean.md)、
[spec 68](../specs/68-rwc-test.md)、[spec 70](../specs/70-optimization-levels.md)、
[spec 73](../specs/73-warnings.md)、[spec 84](../specs/84-multiple-errors.md)

### 1.3 環境変数

| 変数 | 読む側 | 意味 |
|---|---|---|
| `NO_COLOR` | コンパイラ | 何か設定すると、エラーと警告に色を付けない |
| `RW_OPT_LEVEL` | コンパイラ | `-O` を省略したときの最適化レベル（0–3、既定 2） |
| `RW_INCREMENTAL` | コンパイラ | `1` にすると、`--incremental` を付けなくても常に差分だけをビルドする |
| `RW_STDLIB` | コンパイラ | 標準ライブラリのディレクトリ（既定はリポジトリの `stdlib/`） |
| `RW_GC_PREFIX` | コンパイラ（`scripts/gc-prefix.sh`） | Boehm GC のインストール先。pkg-config や brew による探索より優先 |
| `RW_WORKERS` | 実行時 | ファイバーを実行するワーカースレッド数（1–64、既定は CPU 数） |
| `RW_PREEMPT_MS` | 実行時 | プリエンプションのタイムスライス（ミリ秒、0–60000、既定 10、0 で無効） |
| `RW_AIO_THREADS` | 実行時 | ブロッキング I/O を肩代わりするスレッドプールの大きさ（1–64、既定 4） |
| `RW_OPENSSL_DIR` | 実行時 | `tls://` が使う OpenSSL 3 のライブラリのディレクトリ（既定では自動で探す） |

実行時に読む変数のうち数値をとる 3 つは、範囲外や数値でない値を無視して既定値を使います。
`RW_OPT_LEVEL` に数字以外を書くと無視されますが、4 以上の数字はエラーです。

---

## 2. 字句構造

EBNF による完全な文法は [spec 02](../specs/02-syntax-and-types.md) にあります。
この章ではトークンを説明します。

### 2.1 コメントと行

- ソースは UTF-8 のテキストです。
- `#` から行末まではコメントです。複数行コメントはありません。
- 文は 1 行に 1 つです。`()`、`[]`、`{}` の中では改行・コメント・
  インデントが無視されるので、長い式やリスト、仮引数列を複数行に書けます。
  行継続の `\` はありません。括弧を使ってください。
- 括弧で囲んだ並びには末尾カンマを付けられます: `[1, 2,]`、`f(a, b,)`。
- 空行とコメントだけの行はインデントの計算から除外されます。

### 2.2 インデント

ブロックは Python と同じくインデントで表します。`:` で終わる行の次の行を
1 段深くし、元の深さに戻るとブロックが閉じます。

- インデント幅は自由ですが、同じブロック内では揃えます。閉じたときに
  外側のどの深さとも一致しなければエラーです。
- 1 行のインデントにタブと空白を混ぜるとエラーです。
- 空のブロックは書けません。`pass` を書きます（[4.9](#49-break--continue--pass)）。

### 2.3 識別子

英字または `_` で始まり、英字・数字・`_` が続きます。大文字と小文字は
区別されます。キーワードは識別子に使えません。

### 2.4 キーワード

字句解析器が予約しているキーワードは次の 44 個です。

```
def return if elif else while for in break continue match case
assert with defer lambda and or not true false
spawn await class enum type import from as extern
void int float bool string Bytes List Option Result Future
Some None Ok Err
```

`extern` は C 関数の宣言に使います（[4.16](#416-c-の呼び出しextern-c)）。

### 2.5 文脈で特別扱いされる名前

次の名前はキーワードではありませんが、特定の位置で特別な意味を持ちます。

| 名前 | 意味を持つ位置 |
|---|---|
| `Dict`, `Callable`, `Channel`, `ptr`, `tuple` / `Tuple` | 型の位置で `[` が続くとき |
| `Mutex` | 型名として |
| `Never` | 関数の戻り値型として（[4.1](#41-関数)） |
| `range` | `for x in range(...)` のヘッダ内だけ |
| `select` | `select:` だけの行で文として（[6.3](#63-チャネル)） |
| `pass` | `pass` だけの行で文として（[4.9](#49-break--continue--pass)） |
| `self` | メソッドの第 1 引数 |
| `trait`, `impl` | トップレベルの項目の先頭（[4.18](#418-trait)） |
| `Self` | trait と impl の中で型として |
| `_` | タプル分解で値を捨てる、値の `match` でワイルドカード |
| `str` など組み込み関数名 | 関数呼び出しとして（[8 章](#8-組み込み関数リファレンス)） |

`int(...)` と `float(...)` はキーワードですが、`(` が続くと変換関数として
扱われます。

### 2.6 リテラル

**整数**（`int`、64 ビット符号付き）

| 形式 | 例 |
|---|---|
| 10 進 | `0`, `42`, `1_000_000` |
| 16 進 | `0xff`, `0XFF` |
| 8 進 | `0o17` |
| 2 進 | `0b1010` |

- `_` は数字と数字の間に 1 つずつ置けます。接頭辞の直後、先頭、末尾、連続は
  エラーです。
- 負の数のリテラルはなく、`-5` は単項マイナスです。
- 先頭に 0 が付いた 10 進（`007`）はエラーです。8 進は `0o7` と書きます。
  0 だけの並び（`000`）は使えます。

**浮動小数点数**（`float`、IEEE 754 倍精度）

`3.14`、`1e10`、`2.5E-3`、`1_000.5` のように書きます。小数点の前後には
どちらも数字が必要です（`.5` や `5.` は書けません）。指数部があれば小数点は
なくても `float` になります。

**文字列**（`string`）

二重引用符で囲みます。単一引用符の文字列はありません。三重引用符（後述）を
使わない限り、文字列は 1 行で閉じなければなりません。使えるエスケープは
次のものだけで、それ以外はエラーです。

| エスケープ | 意味 |
|---|---|
| `\n` | 改行 |
| `\t` | タブ |
| `\r` | 復帰 |
| `\\` | バックスラッシュ |
| `\"` | 二重引用符 |
| `\0` | NUL バイト |
| `\x1b` | そのコードの ASCII 文字。16 進数 2 桁で `7f` まで |
| `\u{1F600}` | そのコードの Unicode 文字（UTF-8）。16 進数 1〜6 桁 |

`r"..."` は raw 文字列で、バックスラッシュも普通の文字です。`r"\d"` は
2 文字になります。`"` は含められません。

`"""..."""` は複数行にわたって書け、`"` も含められます。開始の引用符の次の行
から書き始めると、その改行とソースの字下げは取り除かれます。

```rw
def usage() -> string:
    return """
        Usage: rw FILE
          -h  help
        """                 # "Usage: rw FILE\n  -h  help\n"
```

取り除くのは、空行を除くすべての行と、終わりの引用符の行に共通する字下げです。
末尾に改行を付けたくないときは、終わりの引用符を最後の文字のすぐ後に書きます。
接頭辞も使えます（`r"""..."""`、`f"""..."""`）。

**f-string**

`f"..."` の中の `{式}` は、その式に `str()` を適用した結果に置き換わります。
`{{` と `}}` はそれぞれ `{`、`}` そのものです。テキスト部分では通常の
エスケープが使えます。式の中に文字列リテラルや括弧を書けます
（`f"{d["k"]}"`）。`!r` や `=` はありません。
`f"a{x}b"` は `"a" + str(x) + "b"` に展開されるので、式には `str()` が
受け付ける型（[3.13](#313-等値順序print)）を使えます。

式の後に `:` を書くと、書式を指定できます。形は Python と同じ
`[[埋める文字]揃え][+][0][幅][.精度][型]` です。

| 部分 | 意味 |
|---|---|
| `<` `>` `^` | 左、右、中央に揃える。余白は直前の文字（省略時は空白）で埋める。省略時は、数値は右、それ以外は左に揃える |
| `+` | 正の数にも符号を付ける |
| `0` | 数値の符号の後を 0 で埋める |
| 幅 | 最小の文字数（コードポイント数）。1000 まで |
| `.精度` | `f` と `e` の小数点以下の桁数（省略時は 6）。100 まで |
| `d` `x` `X` `o` `b` | 整数を 10 進、16 進、8 進、2 進で表す。接頭辞は付かない |
| `f` `e` | `float` を固定小数点、または指数で表す |

`f"{3.14159:.2f}"` は `3.14`、`f"{255:08x}"` は `000000ff` になり、
`f"{name:<10}|"` は `name` を 10 文字に揃えます。式の型に合わない指定は
コンパイルエラーです。書式は固定の文字列で、中に `{式}` は書けません。

**バイト列**（`Bytes`）

`b"..."` はバイト列です。ASCII 文字と、`\u{...}` を除く文字列のエスケープを
書けます。`\xNN` は `ff` まで使えます（`b"\x89PNG\r\n"`）。`b"""..."""` は
`"""..."""` と同じ規則です。`match` のパターンには使えません。

**真偽値と None**

`true`、`false`（小文字）。`None` は `Option[T]` の値のない側です
（[3.7](#37-optiont-と-resultt-e)）。

詳細: [spec 34](../specs/34-fstrings.md)、[spec 92](../specs/92-format-specs.md)、
[spec 93](../specs/93-string-literals.md)、[spec 94](../specs/94-bytes-operations.md)

### 2.7 演算子と区切り記号

```
+  -  *  /  %  &  |  ^  ~  <<  >>
== !=  <  <=  >  >=
=  +=  -=  *=  /=  %=  &=  |=  ^=  <<=  >>=
(  )  [  ]  {  }  ,  :  .  ->  ?
```

`**`、`//`、`++`、`--`、`!` はありません。

---

## 3. 型

### 3.1 型の一覧

| 型 | 例 | 意味論 |
|---|---|---|
| `int` | `42` | 64 ビット符号付き整数。値 |
| `i8` … `i32`、`u8` … `u64` | `x: u8 = 255` | 幅を指定した整数（[3.2](#32-intfloatbool)）。値 |
| `float` | `3.14` | 倍精度浮動小数点数。値 |
| `bool` | `true` | 値 |
| `string` | `"hi"` | 不変のバイト列。値 |
| `Bytes` | `b"hi"` | 不変のバイト列。値 |
| `List[T]` | `[1, 2, 3]` | 不変のリスト。値 |
| `Dict[K, V]` | `{"a": 1}` | 挿入順を保つハッシュ表。参照 |
| `tuple[T1, ..., Tn]` | `("ann", 31)` | 2 要素以上の組。値 |
| `Option[T]` | `Some(1)`, `None` | 値があるかもしれない。値 |
| `Result[T, E]` | `Ok(1)`, `Err("bad")` | 成功か失敗。値 |
| `Callable[[P...], R]` | `add`, `lambda x: x + 1` | 関数値（クロージャを含む） |
| `Future[T]` | `spawn f()` | 実行中のファイバーの結果 |
| `Channel[T]` | `chan_new(8)` | ファイバー間のチャネル。参照 |
| `Mutex` | `mutex_new()` | ロック。参照 |
| `RWLock` | `rwlock_new()` | 読み書きロック。参照 |
| `CondVar` | `cond_new()` | 条件変数。参照 |
| `ptr[T]` | `cstr("hi")` | 不透明な C のポインタ（[4.16](#416-c-の呼び出しextern-c)）。値 |
| レコード | `Point(1, 2)` | `class` で宣言した型。参照 |
| 列挙型 | `Color.Red` | `enum` で宣言した型。値 |
| `void` | — | 戻り値がないことを表す。戻り値の型と `Callable` の戻り値、`Future[void]` にだけ書ける |

`void` は変数、引数、フィールド、リスト要素、`Option` などの中身には
使えません。

暗黙の型変換はありません。`int` と `float`、あるいは異なる整数型どうしを
混ぜた演算も書けないので、`float(n)` や `int(b)` のように明示的に変換します。

### 3.2 int、float、bool

- `int` の `+`、`-`、`*` はオーバーフローすると 2 の補数で折り返します。
  オーバーフローを検出したり上限で止めたりするには
  [5.11](#511-オーバーフローを扱う演算) の関数を使います。
- `int` の `/` は 0 方向への切り捨て、`%` の符号は被除数と同じです
  （`-7 / 2 == -3`、`-7 % 2 == -1`。Python とは異なります）。0 による除算は
  実行時エラーです（[9.2](#92-実行時チェック)）。
- `float` の `%` は C の `fmod` と同じで、符号は被除数に従います。
  `1.0 / 0.0` は `inf` です。
- `bool` は `true` / `false` だけで、整数とは相互に変換されません
  （`int(true)` は 1）。

**幅を指定した整数** `i8`、`i16`、`i32`、`u8`、`u16`、`u32`、`u64` は
ビット幅が固定の整数です。`i64` と `isize` は `int` の別名、`usize` は
`u64` の別名です。値としては `int` と同じ場所（フィールド、リスト、
Option、チャネル、`spawn`、値の `match` など）で使えますが、添字、`len`、
`range`、`int` を受け取る組み込み関数は `int` のままです。

- 整数リテラルは文脈が期待する整数型になります
  （[3.14](#314-期待型による型付け)）。演算子のもう一方の項も文脈に含まれ、
  `x: u8` のとき `x + 1` の `1` は `u8` です。範囲に収まらないリテラルは
  コンパイルエラーです。
- 演算は型の幅で折り返します。符号なし型の除算・シフト（`>>` は論理
  シフト）・比較は符号なしで行います。符号なし型への単項 `-` はエラーです。
- 変換には型名を使います: `u8(x)`、`int(x)`、`u64(x)`。整数型どうしでは
  切り詰めるか拡張し、ビット列を保ちます（`u8(-1) == 255`、
  `i8(200) == -56`）。

```rw
def checksum(data: List[u8]) -> u8:
    s: u8 = 0
    for x in data:
        s += x          # 256 を法として折り返す
    return s
```

詳細: [spec 80](../specs/80-sized-integers.md)

### 3.3 string と Bytes

`string` も `Bytes` も不変のバイト列で、長さやインデックスはバイト単位です。
UTF-8 として正しいかどうかは検査されず、大文字小文字の変換や空白の判定は
ASCII だけが対象です。テキストは UTF-8 で表す約束で、文字数の計算、文字ごとの
分割、検査には標準ライブラリの [`utf8`](stdlib.md#utf8-テキストの文字) を使います。
文字を表す型はなく、コードポイントは `int` です。

- `string`: `+` で連結、`==` / `!=` で比較、`<` などでバイトの辞書順比較、
  `s[i]`（1 バイトの `string`）、`s[a:b]`、`for c in s`（1 バイトずつ）。
- `Bytes`: I/O やバイナリデータ用のバイト列です。要素は `u8` で、`b[i]`、
  `for x in b`、`x in b` は数値を扱います。`+`、`==` / `!=`、`len`、`b[a:b]` は
  文字列と同じで、`<` はありません。表示は `b"ab\x00"` のようなリテラルの形
  です。`bytes_from_str` / `str_from_bytes` で `string` と、
  `bytes_from_list` / `list_from_bytes` で `List[u8]` と相互に変換します。

詳細: [spec 07](../specs/07-string-builtins.md)、[spec 08](../specs/08-bytes-type.md)、
[spec 18](../specs/18-string-search.md)、[spec 28](../specs/28-string-builtins.md)、
[spec 94](../specs/94-bytes-operations.md)、[spec 111](../specs/111-text-and-utf8.md)

### 3.4 List[T]

`List[T]` は任意の `void` 以外の型 `T` のリストで、入れ子にもできます
（`List[List[string]]`）。リストは不変です。

- 作り方: リテラル `[e1, ..., en]`、または `list_new()`。
- 要素の追加: `list_push(xs, v)` は `v` を末尾に加えた**新しい**リストを
  返し、`xs` は変わりません。`xs = list_push(xs, v)` と書きます。
- `xs[i]`（負の `i` は末尾から数える。範囲外は実行時エラー）、
  `xs[a:b]`（新しいリスト）、`for x in xs`、`len(xs)`。
- `xs[i] = v` はコンパイルエラーです。

空のリテラル `[]` と `list_new()` は、期待される型
（[3.14](#314-期待型による型付け)）から要素の型を決めます。期待型が
なければ `List[int]` です。

```rw
def main() -> int:
    names: List[string] = []
    names = list_push(names, "ann")
    names = list_push(names, "bob")
    for n in names:
        print(n)
    print(names[-1])
    print(len(names[1:]))
    return 0
```

**内包表記**

`[e for x in xs]` は各 `x` に対する `e` を並べた新しいリストです。
`[e for x in xs if cond]` は `cond` が真のものだけを並べます。

```rw
def main() -> int:
    ages = {"ann": 31, "bob": 17}
    print([n * n for n in range(1, 4)])                        # [1, 4, 9]
    print([name for name, age in dict_items(ages) if age > 18]) # ["ann"]
    return 0
```

- `in` の後には、`range(...)` を含めて `for` が受け付けるもの
  （[4.8](#48-for)）をすべて書けます。
- 変数は角括弧の中だけで有効で、外側にある同じ名前の変数を隠します。
- `for` は 1 つ、`if` は 1 つまでです。入れ子のリストは、内包表記を要素にして
  `[[x * y for x in xs] for y in ys]` と書きます。
- リストをその場で伸ばすので、ループで `list_push` を呼ぶよりずっと速くなります。
- dict の内包表記はありません。

詳細: [spec 09](../specs/09-list-type.md)、[spec 22](../specs/22-generic-list.md)、
[spec 29](../specs/29-list-syntax.md)、[spec 102](../specs/102-list-comprehensions.md)

### 3.5 Dict[K, V]

キー `K` は整数型、`bool`、`string`、列挙型、タプルのいずれかです。タプルの
要素や列挙型の値も、これらの型に限ります。値 `V` は `void` 以外の任意の型です。辞書は
ヒープ上のオブジェクトで、代入や引数渡しは参照を共有します。

- 作り方: リテラル `{k: v, ...}`、または `dict_new()`。`{}` と `dict_new()`
  は期待型が必要で、ないとエラーです。リテラルでキーが重複すると最後の
  値が残ります。
- `d[k]`（キーがなければ実行時エラー）、`d[k] = v`、`d[k] += 1` などの
  複合代入。
- `dict_get` / `dict_has` / `dict_remove` / `dict_keys` / `dict_values`、
  `len(d)`。
- `for k in d` はキーを挿入順に回ります。開始時のキーのスナップショットを
  回るので、ループ中に辞書を変更しても安全です。再代入したキーは位置を
  保ち、削除して追加し直したキーは末尾に移ります。
- 複数のファイバーからの同時更新は同期されません。`Mutex` で守ります。

```rw
def main() -> int:
    counts: Dict[string, int] = {}
    for w in str_split("a b a c a", " "):
        if dict_has(counts, w):
            counts[w] += 1
        else:
            counts[w] = 1
    for w in counts:
        print(w + " " + str(counts[w]))
    return 0
```

詳細: [spec 31](../specs/31-dict.md)、[spec 36](../specs/36-dict-literals.md)、
[spec 90](../specs/90-dict-keys.md)

### 3.6 タプル

`tuple[T1, ..., Tn]`（`Tuple[...]` とも書ける）は 2 要素以上の不変の組です。

- リテラル `(e1, ..., en)`。`return a, b` もタプルを返します。`(e)` は
  ただの括弧です。1 要素や空のタプルはありません。
- 要素の取得は定数インデックス `t[0]`、`t[-1]` だけです。範囲外の定数は
  コンパイルエラーです。
- 分解代入 `a, b = t`（[4.5](#45-代入)）。
- 比較と表示は要素ごとに行います（[3.13](#313-等値順序print)）。

```rw
def divmod_(a: int, b: int) -> tuple[int, int]:
    return a / b, a % b

def main() -> int:
    q, r = divmod_(17, 5)
    pair = ("ann", 31)
    print(f"{pair[0]} is {pair[1]}, q={q} r={r}")
    return 0
```

詳細: [spec 37](../specs/37-tuples.md)

### 3.7 Option[T] と Result[T, E]

`Option[T]` は `Some(x)` か `None`、`Result[T, E]` は `Ok(x)` か `Err(e)` です。
`T` と `E` は `void` 以外の任意の型で、入れ子にできます。中身を取り出すには
`match`（[4.10](#410-match)）か `if case`（[4.6](#46-if--elif--else)）を使うか、
`?` で呼び出し元へ伝播します（後述）。次の関数も使えます。

| 関数 | `Some(v)`、`Ok(v)` のとき | `None`、`Err(e)` のとき |
|---|---|---|
| `unwrap_or(x, default)` | `v` | `default`。どちらの場合も評価される |
| `unwrap(x)` | `v` | `panic("unwrap of None")` か `panic("unwrap of Err: <e>")` |
| `expect(x, msg)` | `v` | `panic(msg)` か `panic("<msg>: <e>")` |
| `map_err(r, f)` | `Ok(v)` | `Err(f(e))`。`r` は `Result` |

`None`、`Some(...)`、`Ok(...)`、`Err(...)` は期待型があればその型になります。
期待型がないときは、`Some(x)` は `Option[x の型]`、`None` は `Option[int]`、
`Ok(x)` は `Result[x の型, int]`、`Err(e)` は `Result[int, e の型]` です。
ただし型注釈のない宣言 `x = None`、`x = Ok(1)`、`x = Err(...)` は推論できず
エラーになります。

```rw
def parse(s: string) -> Result[int, string]:
    match str_to_int(s):
        case Some(n):
            return Ok(n)
        case None:
            return Err("not a number: " + s)

def main() -> int:
    match parse("x1"):
        case Ok(n):
            print(n)
        case Err(msg):
            print(msg)
    return 0
```

**`?` による伝播** `x?` は `Some` / `Ok` の中身を取り出します。`x` が
`None` や `Err(e)` のときは、それを囲む関数（最も内側の `def` か `lambda`）が
代わりに `None` / `Err(e)` を返します。このとき `return` と同じく、保留中の
`defer` と `with` の後始末が実行されます。`Option` に使うときは関数の戻り値も
`Option`、`Result[T, E]` に使うときは同じ `E` を持つ `Result[_, E]` で
なければなりません。`?` は呼び出しやフィールドアクセスと同じ強さで結合します
（`f(x)?.name`）。`await` した値を取り出すには `(await fut)?` と書きます。
`defer` の中では使えません。
エラーの型が違うときは、`map_err(parse(s), lambda msg: AppError.Parse(msg))?`
のように先に変換します。

```rw
def add(a: string, b: string) -> Result[int, string]:
    x = parse(a)?        # a が数でなければ Err(...) を返す
    y = parse(b)?
    return Ok(x + y)
```

詳細: [spec 10](../specs/10-option-type.md)、[spec 11](../specs/11-result-type.md)、
[spec 30](../specs/30-generic-option-result.md)、[spec 79](../specs/79-error-handling.md)、
[spec 96](../specs/96-if-case-unwrap.md)

### 3.8 Callable（関数値）

`Callable[[P1, ..., Pn], R]` は関数値の型です。引数がなければ
`Callable[[], R]`、戻り値がなければ `R` に `void` を書きます。型は構造的に
比較されます（引数と戻り値の型が同じなら同じ型）。

関数値になるもの:

- トップレベル関数の名前（呼び出さずに書く）、`from` で取り込んだ関数名、
  `mod.f`
- 入れ子の `def` と `lambda`（[4.15](#415-クロージャ入れ子の-def-と-lambda)）
- レコードを伴うメソッド `obj.m` と、静的メソッド `Class.f`
  （[4.14](#414-レコードとメソッド)）

関数値は変数、引数、戻り値、レコードのフィールド、リストの要素に入れられ、
`h(x)`、`r.handler(x)`、`pick()(x)` のように呼べます。組み込み関数は
値にできません。関数値の呼び出しにキーワード引数は使えません。
関数値どうしの `==` はありません。

詳細: [spec 21](../specs/21-function-values.md)、[spec 71](../specs/71-closures.md)

### 3.9 Future、Channel、Mutex

- `Future[T]`: `spawn f(...)` の結果です。`await` で値を取り出します。
  1 つの `Future` を `await` できるのは 1 回だけです。
- `Channel[T]`: ファイバー間で値を送るチャネルです。参照です。
- `Mutex`: ロックです。参照です。

使い方は [6 章](#6-並行処理) を見てください。

### 3.10 レコード（class）

`class` はフィールドを持つ名前付きのレコード型を宣言します。レコードは
ヒープ上のオブジェクトで、代入や引数渡しは参照をコピーします。ある名前を
通じた書き換えは、同じレコードを指す他の名前からも見えます。

```rw
class Point:
    x: int
    y: int

    def norm1(self) -> int:
        return self.x + self.y

    def shift(self, dx: int = 1) -> void:
        self.x += dx

def main() -> int:
    p = Point(1, 2)
    q = p
    q.x = 10
    print(p.x)            # 10: p と q は同じレコード
    p.shift(dx=5)
    print(p.norm1())      # 17
    r = Point(y=4, x=3)   # フィールド名をキーワードにして渡せる
    print(r.x)
    return 0
```

- フィールドは `name: Type` を 1 行に 1 つ書きます。同じモジュールの後方で
  宣言したクラスも型として使えます（`next: Option[Node]` のような再帰も可）。
- コンストラクタ `Name(e1, ..., en)` はフィールドごとに 1 つの引数を宣言順に
  取ります。キーワード引数でも渡せます。
- `name: Type = 式` と書くとフィールドに既定値が付き、コンストラクタの引数を
  省略したときに使われます。式は定数式（[4.3](#43-定数)）なので、辞書や
  レコードは書けません。既定値のあるフィールドは後ろにまとめます。
- `e.field` で読み、`e.field = v` / `e.field += v` で書きます。
- メソッドについては [4.14](#414-レコードとメソッド) を見てください。
- 「値のないレコード」はありません。必要なら `Option[Point]` を使います。
- `==` は同じレコードかどうかではなく、フィールドの値を比べます
  （[3.13](#313-等値順序print)）。

詳細: [spec 20](../specs/20-records.md)、[spec 33](../specs/33-methods.md)、
[spec 98](../specs/98-record-extras.md)

### 3.11 型エイリアス

`type Name = Type` はモジュールのトップレベルで型に別名を付けます。

```rw
type Handler = Callable[[string], string]
type Score = Dict[string, int]
```

前方参照はできず、後のエイリアスから前のエイリアスを参照することはできます。
別のモジュールからは `m.Handler` か `from m import Handler` で使います
（[7.1](#71-import-の書き方)）。エイリアスを構成する型まで import する必要は
ありません。エイリアスは型の名前にすぎず、`Handler(...)` で値は作れません。

詳細: [spec 100](../specs/100-alias-imports.md)

### 3.12 値の意味論と参照の意味論

| 値として振る舞う型 | 参照として振る舞う型 |
|---|---|
| 整数型, `float`, `bool`, `string`, `Bytes`, `List[T]`, `tuple[...]`, `Option[T]`, `Result[T, E]`, 列挙型 | レコード、`Dict[K, V]`, `Channel[T]`, `Mutex` |

値の型は不変なので、代入や引数渡しでコピーされたように振る舞い、受け取った
側の操作が元の変数に影響することはありません。ただし、値の型の中に入れた
レコードや辞書は参照のままです（`List[Point]` の要素の `Point` を書き換えると、
同じレコードを指す他の場所からも見えます）。参照の型は 1 つのオブジェクトを
共有し、書き換えは全員から見えます。この区別はクロージャのキャプチャ
（[4.15](#415-クロージャ入れ子の-def-と-lambda)）にもそのまま当てはまります。

`spawn` の引数と、クロージャがキャプチャする変数も同じ扱いです。値はコピーされ、
参照は共有されます。複数のファイバーが同じレコードや辞書を使い、どれかが書き込む
場合は、`Mutex` か `RWLock` で守るか、チャネルで受け渡してください。コンパイラは
検査しません。守らずに書き込むと、更新が失われたり、`Dict` が壊れて操作が終わらなく
なったりします。

メモリは Boehm GC が回収します。明示的な解放はありません。ファイルやソケットなどの
ディスクリプタは GC では閉じられないので、`with` か `defer`
（[4.12](#412-with--defer)）を使ってください。

詳細: [spec 67](../specs/67-garbage-collection.md)、
[spec 113](../specs/113-values-and-sharing.md)

### 3.13 等値、順序、print

| 操作 | 使える型 |
|---|---|
| `==`, `!=` | 整数型, `float`, `bool`, `string`, `Bytes`, `ptr[T]` と、それらからなる複合型（両辺が同じ型） |
| `<`, `<=`, `>`, `>=` | 整数型, `float`, `string`（両辺が同じ型。文字列はバイトの辞書順） |
| `print(x)`, `str(x)`, `f"{x}"`, `assert_eq(a, b)` | 整数型, `float`, `bool`, `string`, `Bytes` と、それらからなる複合型 |

複合型は `List`、`Dict`、タプル、`Option`、`Result`、列挙型、レコードです。
比較は構造で行います。リストは長さと各要素が等しいとき、辞書は同じキーに
等しい値があるとき（順序は問いません）、レコードはすべてのフィールドが
等しいときに等しくなります。関数値、`Mutex`、`Channel`、`Future` を含む型は
比較も表示もできません。エラーには、原因の型が示されます。

```rw
class Point:
    x: int
    y: int

print([Point(1, 2)] == [Point(1, 2)])       # true
print({"a": Some(1)})                       # {"a": Some(1)}
print(f"{Point(1, 2)} {("x", 0.5)}")        # Point(x=1, y=2) ("x", 0.5)
print(find(xs) == None)                     # None は find(xs) の型になる
```

複合型の中の文字列は、引用符付きのリテラルとして表示します。自分自身を含む
レコードや辞書は、繰り返しの箇所を `Node(...)` や `{...}` と表示し、`==` も
必ず終わります。長い連結リストのように数百段も入れ子になった値では、`spawn`
したファイバーの 64 KiB のスタックが溢れることがあります。これは深い再帰
一般と同じ制限です。

`print` は値と改行を標準出力に書きます。`float` の表示は C の `%g`（有効
数字 6 桁）なので、`print(1.0 / 3.0)` は `0.333333` です。`str(float)` は
読み戻すと同じ値になる最短の表記（`%.15g`、`%.16g`、`%.17g` の順に試す）を
返すので、全桁が必要なら `print(str(x))` または f-string を使います。
どちらも `2.0` は `2`、`1e100` は `1e+100` と表示します。`bool` は
`true` / `false` です。

### 3.14 期待型による型付け

次の式は、それ自身だけでは型が決まらないため、文脈が期待する型を使います。

| 式 | 期待型がないとき |
|---|---|
| `[]`, `list_new()` | `List[int]` |
| `{}`, `dict_new()` | エラー |
| `chan_new(n)` | エラー |
| `None`, `Some(x)`, `Ok(x)`, `Err(e)` | [3.7](#37-optiont-と-resultt-e) の既定 |
| `lambda ...` | エラー |
| 整数リテラル | `int` |

期待型を与える文脈は、型注釈付きの宣言、既存変数への代入、`return`、関数・
メソッド・コンストラクタの引数、リストやタプルや辞書リテラルの要素、
`list_push` の第 1 引数、条件式の両方の枝です。整数リテラルについては、
算術・ビット・比較演算子のもう一方の項と、値の `match` の対象も文脈になります。

### 3.15 列挙型

`enum` は、決まった名前付きの値の集合からなる型を宣言します。値は
`Name.Variant` と書きます。

```rw
enum Light:
    Red
    Yellow
    Green

def next(l: Light) -> Light:
    match l:
        case Light.Red:
            return Light.Green
        case Light.Green:
            return Light.Yellow
        case Light.Yellow:
            return Light.Red
```

- バリアントは 1 行に 1 つ書きます。バリアントは 1 つ以上必要で、同じ名前は
  2 度書けません。
- 列挙型はレコードと同じように型として使えます（型注釈、フィールド、
  `List[Light]`、`Option[Light]`、タプルなど）。取り込み方もレコードと同じ
  です（`from m import Light`、`m.Light`、`m.Light.Red`）。
- 値は `==` / `!=` で比較し、`case Light.Red:` で照合します
  （[4.10](#410-match)）。全バリアントを書いた `match` には `case _:` が
  要りません。
- `print` と `str()` は `Light.Red` と表示します。順序比較と算術はなく、
  `int` との相互変換もできません。`Dict` のキーには使えます。

**値を持つバリアント**: バリアントには、型を並べて値を持たせられます。
列挙型が自分自身を含むこともできます。

```rw
enum Expr:
    Num(int)
    Add(Expr, Expr)
    Unknown

def eval(e: Expr) -> Option[int]:
    match e:
        case Expr.Num(n):
            return Some(n)
        case Expr.Add(a, b):
            return Some(eval(a)? + eval(b)?)
        case Expr.Unknown:
            return None
```

- `Expr.Num(1)` のように、型ごとに位置引数を 1 つ渡して値を作ります。値を
  持たないバリアントは括弧を付けずに書きます。
- 値は `match` で取り出します（[4.10](#410-match)）。
- `==` はバリアントとその値を比べます。

詳細: [spec 77](../specs/77-enums.md)、[spec 87](../specs/87-enum-payloads.md)

---

## 4. 宣言と文

### 4.1 関数

```rw
def greet(name: string, greeting: string = "hello", times: int = 1) -> string:
    out = ""
    for i in range(times):
        out += greeting + ", " + name + "\n"
    return out
```

- 引数と戻り値の型注釈は必須です。戻り値がなければ `-> void` と書きます。
- 既定値は、引数と同じ型の定数式（[4.3](#43-定数)）です。式の中の名前は、
  関数を定義したモジュールのものになります。既定値のある引数は後ろに
  まとめます。
- 呼び出しでは位置引数の後に `name=value` のキーワード引数を書けます。
  未知のキーワード、同じ引数への二重指定、必須引数の欠落はエラーです。
  キーワード引数はユーザー定義の関数、メソッド、コンストラクタ、`spawn` で
  使えます。組み込み関数と関数値には使えません。
- 最後の引数を `*name: T` と書くと、残りの引数をいくつでも受け取れます。関数の中では
  `List[T]` です。呼び出しでは値を並べるか、`*xs` でリストを丸ごと渡します
  （`total(1, 2)`、`total(*xs)`）。トップレベルの関数とメソッドで使えます。関数値に
  すると、普通の `List[T]` の引数になります。
- `void` 以外を返す関数は、すべての経路で `return` しなければなりません。
  コンパイラは `if`/`else` の両方の枝、`match` のすべての腕を見て判断します。
  次の 2 つは、後に何も実行されないので `return` と同じに扱います。
  そのループを抜ける `break` のない `while true:` と、`panic`、`os_exit`、
  `-> Never` と宣言した関数を呼ぶ文です。それ以外のループの後には `return` が
  必要です。
- `-> Never` は、呼び出し元に戻らない関数の宣言です。`return` は書けず、末尾に
  到達できてもいけません。使えるのはトップレベルの関数、メソッド、`extern` の
  関数だけです。関数値にすると、戻り値は `void` になります。
- 同じモジュールの関数は定義順に関係なく呼べます。オーバーロードはありません。
- 組み込み関数と同じ名前の関数は、修飾なしで呼ぶと組み込み関数が選ばれます。
  組み込み関数の名前は避けてください。

```rw
def fail(msg: string) -> Never:
    print("error: " + msg)
    os_exit(2)

def port(s: string) -> int:
    match str_to_int(s):
        case Some(n):
            return n
        case None:
            fail("not a number: " + s)
```

詳細: [spec 41](../specs/41-default-keyword-args.md)、[spec 95](../specs/95-panic-never.md)、
[spec 116](../specs/116-variadic-parameters.md)

### 4.2 変数

```rw
def main() -> int:
    count: int = 0            # 型注釈付きの宣言
    names = ["a", "b"]        # 右辺から型を推論（List[string]）
    count = count + len(names)
    print(count)
    return 0
```

- `x: T = e` は型 `T` の変数を宣言します。
- まだ宣言されていない名前への `x = e` は、`e` の型で変数を宣言します。
  右辺が型を決めない場合（`[]`、`{}`、`None`、`list_new()`、`dict_new()`、
  単独の `Ok(...)` / `Err(...)`、`void` の式）はエラーなので、型注釈を付けます。
- 宣言後の代入は同じ型でなければなりません。型を広げる代入はありません。
- 同じスコープで同じ名前を 2 回宣言するとエラーです。
- スコープ: 関数本体が 1 つのスコープで、`if`/`elif`/`else`、`while`、
  `for x in ...`、`match` の腕、`with` の本体はそれぞれ内側のスコープを
  作ります。内側で宣言した変数はブロックの外では見えず、外で同じ名前を
  別の型で宣言し直せます。
- 例外として、`for i in range(...)` のループ変数は外側のスコープに宣言され、
  ループの後でも参照できます（値はループを抜けた時点のもの）。
  `for x in xs` のループ変数はループの中だけで有効です。
- ローカル変数は同じ名前の関数や定数を隠せます。

詳細: [spec 32](../specs/32-local-inference.md)

### 4.3 定数

```rw
MAX_BODY: int = 1048576
GREETING: string = "hello"
RATIO: float = -0.5
LIMIT: int = 4 * MAX_BODY
PORTS: List[int] = [80, 8000 + 80]
```

- モジュールのトップレベルに `NAME: T = 定数式` と書きます。
- 定数式に使えるのは、リテラル、他の定数、列挙型の値（中身のあるものも可）、
  [5 章](#5-式と演算子) の演算子、リスト、タプル、`Some` / `None` / `Ok` /
  `Err` です。関数呼び出し、f-string、辞書、レコード、関数は使えません。
- 値はコンパイラが計算します。定数を並べる順序は自由ですが、自分自身に
  依存する定数はエラーです。整数の桁あふれと 0 除算、範囲外のシフト量も
  エラーになります。
- 定数を使っても、リストを含めてメモリは確保されません。代入するとエラー
  ですが、型注釈付きの宣言で同じ名前のローカル変数を作って隠すことはできます。
- 他のモジュールからは `mod.NAME` または `from mod import NAME` で使えます。
- 名前は関数、クラス、エイリアス、他の定数、組み込み関数と重複できません。

詳細: [spec 35](../specs/35-constants.md)、[spec 97](../specs/97-constant-expressions.md)

### 4.4 型エイリアスとレコード

[3.11](#311-型エイリアス) と [3.10](#310-レコードclass) を見てください。

### 4.5 代入

| 形 | 意味 |
|---|---|
| `x = e` | 変数への代入（未宣言なら宣言） |
| `r.f = e` | レコードのフィールドへの代入。`a.b.c = e` のような連鎖も可 |
| `d[k] = e` | 辞書への代入。リストと文字列へのインデックス代入はエラー |
| `x OP= e` | `x = x OP e`。`OP` は `+ - * / % & \| ^ << >>` |
| `r.f OP= e`, `d[k] OP= e` | フィールドと辞書要素の複合代入 |
| `a, b = e` | タプルの分解 |

- 複合代入は同じ型の規則に従うので、`s += "!"` も書けます。未宣言の変数に
  `x += 1` とするとエラーです。
- フィールドの複合代入の左辺は名前とフィールドアクセスだけからなる経路、
  辞書要素の複合代入は加えてキーがリテラルか単純な経路でなければなりません
  （左辺を 2 回評価するため）。
- 分解代入は右辺のタプルと同じ数の名前を書きます。未宣言の名前は要素の型で
  宣言され、既存の名前は型が一致しなければなりません。`_` は値を捨てます。
- 代入は式ではなく、連鎖代入（`a = b = 0`）もありません。

詳細: [spec 27](../specs/27-compound-assignment.md)、[spec 37](../specs/37-tuples.md)

### 4.6 if / elif / else

```rw
def sign(n: int) -> string:
    if n > 0:
        return "positive"
    elif n == 0:
        return "zero"
    else:
        return "negative"

def main() -> int:
    print(sign(-3))
    return 0
```

条件は `bool` でなければなりません。整数や文字列を真偽値として扱う
暗黙の変換はありません。

`if case パターン = 式:` は、式の値がパターンに一致したときにブロックを
実行します。パターンは `match`（[4.10](#410-match)）と同じで、束縛した名前は
そのブロックの中だけで使えます。`elif case` も同じです。

```rw
def greeting(names: Dict[int, string], id: int) -> string:
    if case Some(name) = dict_get(names, id):
        return "hello, " + name
    return "hello"
```

名前だけのパターンのように必ず一致するものはエラーです。条件を加えるときは、
中に `if` を書きます。

詳細: [spec 96](../specs/96-if-case-unwrap.md)

### 4.7 while

```rw
def main() -> int:
    i = 0
    while i < 3:
        print(i)
        i += 1
    return 0
```

`while ... else` はありません。

`while case パターン = 式:` は、反復のたびに式を評価し、パターンに一致する間だけ
本体を実行します（[4.6](#46-if--elif--else)）。

```rw
def print_all(ch: Channel[int]) -> void:
    while case Some(x) = chan_recv(ch):
        print(x)
```

### 4.8 for

**範囲ループ**

```rw
def main() -> int:
    for i in range(3):            # 0, 1, 2
        print(i)
    for j in range(10, 0, -3):    # 10, 7, 4, 1
        print(j)
    return 0
```

- `range(stop)`、`range(start, stop)`、`range(start, stop, step)`。引数は
  任意の `int` の式で、ループ開始時に 1 回だけ評価されます。
- 半開区間 `[start, stop)` を `step` ずつ進みます。負の `step` は降順、
  `step == 0` は 1 回も回りません。
- ループ変数は `int` です。同じ名前の `int` 変数が既にあれば再利用します
  （別の型ならエラー）。ループ後も参照できます（[4.2](#42-変数)）。
- `range` は `for` のヘッダの中でだけ使えます。

**要素ループ**

```rw
def main() -> int:
    for name in ["ann", "bob"]:
        print(name)
    for ch in "hi":
        print(ch)
    return 0
```

| 反復対象 | ループ変数 |
|---|---|
| `List[T]` | `T` |
| `string` | 1 バイトの `string` |
| `Bytes` | `u8` |
| `Dict[K, V]` | `K`（挿入順） |
| `Channel[T]` | `T`（閉じられて空になるまで受信） |
| メソッド `next(self) -> Option[T]` を持つレコード | `T`（`None` が返るまで `next` を呼ぶ） |

反復対象の式は 1 回だけ評価されます。

**レコード**

メソッド `next(self) -> Option[T]` を持つレコードは、先にリストを作らずに
回せます。状態はレコードに残るので、`break` の後に別のループで回すと、
止まったところから続きます。

```rw
class Countdown:
    n: int

    def next(self) -> Option[int]:
        if self.n == 0:
            return None
        self.n -= 1
        return Some(self.n + 1)

def main() -> int:
    for x in Countdown(3):    # 3, 2, 1
        print(x)
    return 0
```

`for line in bufio.reader(fd):` は、この仕組みで 1 行ずつ読みます。

**分解**

要素がタプルなら、その中身に名前を付けて回せます。`_` は値を捨てます。

```rw
def main() -> int:
    for i, name in enumerate(["ann", "bob"]):     # 0 ann, 1 bob
        print(f"{i} {name}")
    for a, b in zip([1, 2, 3], ["x", "y"]):       # 1 x, 2 y
        print(f"{a} {b}")
    for k, v in dict_items({"a": 1}):             # a 1
        print(f"{k} {v}")
    return 0
```

`enumerate`、`zip`、`dict_items` は、タプルのリストを新しく作って返す関数です
（[8.5](#85-リスト)）。名前は 1 段だけで、`for i, (a, b) in ...` は構文エラー
です。

詳細: [spec 13](../specs/13-for-range-loop.md)、[spec 29](../specs/29-list-syntax.md)、
[spec 91](../specs/91-for-unpacking.md)、[spec 99](../specs/99-iterators.md)

### 4.9 break / continue / pass

最も内側のループを抜ける、または次の反復に進みます。ループの外で使うと
エラーです。範囲ループの `continue` でもループ変数の更新は行われます。
クロージャの本体から外側のループには届きません。

ラベルはありません。何重ものループを一度に抜けるには、ループを関数に入れて
`return` します。

`pass` は何もしません。関数、分岐、ループ、`case`、フィールドのない `class` など、
中身が空になるブロックに書きます。

```rw
def report(r: Result[int, string]) -> void:
    match r:
        case Ok(_):
            pass
        case Err(e):
            print(e)

def main() -> int:
    report(Ok(1))
    report(Err("bad"))    # bad
    return 0
```

詳細: [spec 101](../specs/101-small-syntax.md)

### 4.10 match

`match` には 2 つの形があり、最初の `case` で決まります。

**Option / Result の分解**

```rw
def main() -> int:
    d: Dict[string, int] = {"a": 1}
    match dict_get(d, "a"):
        case Some(v):
            print(v)
        case None:
            print("missing")
    return 0
```

- `case Some(name):` と `case None:`、または `case Ok(name):` と
  `case Err(name):` の組を両方書きます（順序は自由）。片方の欠落、重複、
  Option と Result の腕の混在はエラーです。
- 束縛した名前はその腕の中だけで有効で、中身の型を持ちます。
- `case Some(0):` や `case _:` など、ほかの形の腕が 1 つでもあれば、`match`
  全体が次の「値の match」の規則に従います。

**値の match**

```rw
def describe(code: int) -> string:
    match code:
        case 200 | 204:
            return "ok"
        case 404:
            return "not found"
        case other:
            return "status " + str(other)

def main() -> int:
    print(describe(500))
    return 0
```

- 対象は整数、`string`、`bool`、列挙型、タプル、`Option`、`Result` です。
- パターンはリテラル（負の整数を含む）、列挙型のバリアント（`Light.Red`）、
  それらを `|` でつないだもの、`_`（何にでも一致）、名前（何にでも一致し、
  その値を束縛）です。
- 腕は上から順に試され、最初に一致した腕だけが実行されます。どれにも一致
  しなければ何も実行しません。そうなりうる `match` にはコンパイラが警告
  （`non-exhaustive-match`、[spec 75](../specs/75-match-exhaustiveness.md)）
  を出します。
- 型の合わないパターン、重複したリテラル、何にでも一致する腕の後の腕は
  エラーです。
- 腕がすべての値を覆い（何にでも一致する腕がある、`bool` で `true` と
  `false` を両方書いた、列挙型で全バリアントを書いた、タプルで全組み合わせを
  書いた、のいずれか）、全腕が
  return する場合だけ、`match` 全体が return するとみなされます。

**タプルパターン**

```rw
def quadrant(pt: tuple[int, int]) -> string:
    match pt:
        case (0, 0):
            return "origin"
        case (0, _) | (_, 0):
            return "axis"
        case (x, y):
            return "first" if x > 0 and y > 0 else "other"
```

- 対象はタプルでもかまいません。タプルパターンの各要素はリテラル、列挙型のバリアント、`_`、
  名前（その要素を束縛）、入れ子のタプルパターンのいずれかで、要素数は
  タプルと一致させます。
- タプルパターンは `|` でつなげますが、その場合は名前を束縛できません。
- `_` と名前だけでできたタプルパターンは何にでも一致する腕になります。

**入れ子のパターン**

```rw
def describe(r: Result[int, Option[string]]) -> string:
    match r:
        case Ok(0):
            return "zero"
        case Ok(n):
            return str(n)
        case Err(Some(msg)):
            return msg
        case Err(None):
            return "unknown error"
```

- `Some(p)`、`Ok(p)`、`Err(p)`、`Enum.Variant(p1, ..., pn)` の中にはパターン
  を書けます。リテラル、`_`、名前、タプルパターンのほか、さらに入れ子にも
  できます。
- `|` でつなげますが、その場合は名前を束縛できません。

詳細: [spec 10](../specs/10-option-type.md)、[spec 11](../specs/11-result-type.md)、
[spec 38](../specs/38-value-match.md)、[spec 74](../specs/74-tuple-patterns.md)、
[spec 75](../specs/75-match-exhaustiveness.md)、[spec 77](../specs/77-enums.md)、
[spec 87](../specs/87-enum-payloads.md)

**値としての `match`**

```rw
def parse(s: string) -> Result[int, string]:
    n = match str_to_int(s):
        case Some(v): v
        case None: return Err("not a number: " + s)
    return match n:
        case 0: Err("zero")
        case _:
            half = n / 2
            Ok(half)
```

- `=` と `return` の後でだけ、`match` は値になります。
- `case` の値は、同じ行に書くか、ブロックの最後の行に書きます。すべての `case` が
  同じ型でなければなりません。
- `case` は `return`、`break`、`continue`、または `panic(...)` のように戻らない
  呼び出しで抜けることもできます。
- すべての値を網羅する必要があります。漏れは警告ではなくエラーです。

詳細: [spec 110](../specs/110-match-values.md)

### 4.11 assert

```rw
def main() -> int:
    n = 3
    assert n > 0
    assert n < 10, "n is too large"
    return 0
```

条件は `bool`、メッセージは省略可能な `string` です。失敗すると
`rw: assertion failed: <メッセージ>` を標準エラー出力に書き、終了
ステータス 1 で終わります（メッセージを省略すると `assertion failed`）。

### 4.12 with / defer

```rw
class Res:
    name: string

    def close(self) -> void:
        print("close " + self.name)

def work() -> int:
    defer print("deferred 1")
    defer print("deferred 2")
    with Res("r1") as r:
        print("using " + r.name)
        return 7

def main() -> int:
    print(work())   # using r1 / close r1 / deferred 2 / deferred 1 / 7
    return 0
```

- `defer 呼び出し` は関数が終わるとき（どの `return` でも、末尾に達しても）に
  その呼び出しを実行します。後に登録したものから先に実行し、実行が到達した
  `defer` だけが対象です。
- `defer` は関数本体の最上位にだけ書けます（`if` やループの中は不可）。
  後ろには呼び出し式が必要です。
- `defer` の呼び出しの引数は、登録時ではなく関数を抜けるときに評価されます
  （Go とは異なります）。
- `with 式 [as 名前]:` の式は `Mutex`（入るときにロックし、出るときに
  アンロック）か、引数のない `close(self)` メソッドを持つレコード（出るときに
  `close` を呼ぶ）です。`as` の名前は新しい名前でなければなりません。
- 本体から `return`、`break`、`continue` で抜けるときも後始末が先に実行
  されます。`return` の値は後始末より前に評価されます。

詳細: [spec 47](../specs/47-with-defer.md)

### 4.13 return

`return 式` は値を返し、`return` だけの文は `void` 関数から戻ります。
`return a, b` はタプルを返します。`void` 関数で値を返すこと、`void` 以外の
関数で値なしの `return` はエラーです。

### 4.14 レコードとメソッド

`class` の本体には、フィールドの間や後にメソッドを書けます。

- メソッドは `def name(self, 引数...) -> R:` と書きます。第 1 引数は型注釈の
  ない `self` で、そのクラスの型を持ちます。
- `self` がなければ静的メソッドになり、`Point.origin()` や
  `geo.Point.origin()` のようにクラスを通して呼びます。名前付きの
  コンストラクタに向いています。
- `obj.m(args)` で呼びます。`obj` はローカル変数、フィールドの連鎖、要素、
  呼び出し結果など、そのクラス型の任意の式です。import したクラスの
  メソッドも呼べます。
- メソッドから `self.other()` で他のメソッドを呼んだり、`self.f` を読み書き
  したりできます。既定値とキーワード引数も使えます。
- 呼び出さずに `obj.m` と書くと、そのレコードに対して `m` を呼ぶ関数値に
  なります。`obj` の評価は 1 回だけで、後からレコードに加えた変更も見えます。
  `Point.origin` も関数値になります。
- 同じ名前のフィールドとメソッドは持てません。継承と `__init__` はありません。
- 関数値を持つフィールドも `r.handler(x)` の形で呼べます。

```rw
class Point:
    x: int
    y: int = 0

    def origin() -> Point:
        return Point(0)

    def shift(self, dx: int) -> void:
        self.x += dx

def main() -> int:
    p = Point.origin()
    move: Callable[[int], void] = p.shift
    move(3)
    print(p.x)            # 3
    return 0
```

詳細: [spec 33](../specs/33-methods.md)、[spec 98](../specs/98-record-extras.md)

### 4.15 クロージャ（入れ子の def と lambda）

```rw
def make_adder(n: int) -> Callable[[int], int]:
    def add(x: int) -> int:
        return x + n          # n をキャプチャ
    return add

def apply(f: Callable[[int], int], v: int) -> int:
    return f(v)

def main() -> int:
    inc = make_adder(1)
    print(inc(41))                         # 42
    print(apply(lambda x: x * 2, 21))      # 42
    double: Callable[[int], int] = lambda x: x * 2
    print(double(4))
    return 0
```

- 関数本体の中の `def` 文はクロージャを定義し、`Callable[[P...], R]` 型の
  ローカル変数に束縛します。引数と戻り値の型注釈が必要で、既定値は書けません。
  自分自身の名前で再帰呼び出しできます。
- `lambda a, b: 式` は本体が 1 つの式の関数です。引数と戻り値の型は、文脈が
  期待する `Callable` 型（引数、`Callable` 型で注釈した変数、戻り値、
  レコードのフィールド）から決まり、文脈がなければエラーです
  （`f = lambda x: x` は書けません）。戻り値が `void` の `Callable` なら、
  本体の値は捨てられます。
- **キャプチャは値渡しです。** クロージャは、外側の関数のローカル変数
  （引数を含む）のうち、クロージャより前に宣言されて本体で読まれるものを、
  クロージャが作られた時点（`def` 文の実行時、`lambda` 式の評価時）で
  コピーします。後から外側の変数を変えても、クロージャの中の値は変わりません。
- キャプチャした変数にクロージャの中で代入するとコンパイルエラーです。
  共有して変更したい状態は、レコード、辞書、チャネルのような参照型に入れます。
- クロージャの中のクロージャは、両方の階層からキャプチャできます。
- クロージャは `spawn` で起動できます（[6.1](#61-spawn-と-await)）。

詳細: [spec 71](../specs/71-closures.md)

### 4.16 C の呼び出し（extern "c"）

```rw
extern "c" def strlen(s: ptr[u8]) -> usize
extern "c" def getenv(name: ptr[u8]) -> ptr[u8]
extern "c" def c_write(fd: i32, buf: ptr[u8], n: usize) -> isize as "write"

def main() -> int:
    print(strlen(cstr("hello")))                     # 5
    home = getenv(cstr("HOME"))
    if not ptr_is_null(home):
        print(str_from_cstr(home))
    msg = bytes_from_str("to stderr\n")
    c_write(2, bytes_ptr(msg), usize(len(msg)))
    return 0
```

- モジュールの最上位に `extern "c" def name(引数) -> R` と書くと C 関数を
  宣言できます。`:` と本体を付けると、C からこの名前で呼べる rw の関数の
  定義になります（rw が C を呼んでいる間に限ります）。rw での名前と C のシンボル名が異なる
  ときは `as "シンボル"` で指定します（C の名前が `write` のような rw の
  組み込み関数と同じ場合に必要です）。
- 引数と戻り値に使えるのは整数型（[3.2](#32-intfloatbool)）、`float`
  （`double`）、`bool`、`ptr[T]` です。文字列やバイト列は `cstr(s)`
  （NUL 終端のコピー）や `bytes_ptr(b)` で渡します。
- `ptr[T]` には `ptr_null()`、`ptr_is_null(p)`、`==`、`str_from_cstr(p)`
  （C 文字列のコピー。NULL なら `""`）、`bytes_from_ptr(p, n)`（n バイトの
  コピー）と、下の関数が使えます。
- libc は常にリンクされます。それ以外のライブラリは `-l` / `-L` で指定します:
  `rwc run app.rw -l z`。
- C の呼び出しはワーカースレッドをブロックし、ファイバーの 64 KiB の
  スタック上で実行されます。可変長引数の関数（`printf`）は宣言できません。

C のメモリは、整数、`float`、`bool`、`ptr[T]` へのポインタを通して読み書き
します。

| 関数 | 説明 |
|---|---|
| `ptr_new(v: T) -> ptr[T]` | `v` を入れた新しいメモリ。GC が解放する |
| `ptr_load(p: ptr[T]) -> T` | `p` にある値 |
| `ptr_store(p: ptr[T], v: T) -> void` | `p` に `v` を書く |
| `ptr_load_volatile(p)`、`ptr_store_volatile(p, v)` | 同じ動作だが、最適化で省略や重複、互いの順序の入れ替えが起きない。デバイスのレジスタ用 |
| `ptr_add(p: ptr[T], n: int) -> ptr[T]` | `p` の `n` 要素（バイトではない）後ろ。`n` が負なら前 |
| `ptr_cast(p: ptr[T]) -> ptr[U]` | 同じアドレスを別の型で表す。型は文脈から決まる必要がある |
| `ptr_addr(p: ptr[T]) -> usize` | アドレスの数値 |
| `ptr_from_addr(a: usize) -> ptr[T]` | そのアドレスのポインタ。文脈から型が決まらなければ `ptr[void]` |

```rw
extern "c" def frexp(x: float, exponent: ptr[i32]) -> float

def main() -> int:
    exponent: ptr[i32] = ptr_new(0)
    mantissa = frexp(48.0, exponent)
    print(f"{mantissa} * 2^{ptr_load(exponent)}")    # 0.75 * 2^6
    return 0
```

検査は行いません。NULL、解放済み、範囲外のポインタや、型の境界に揃っていない
ポインタを使うと、C と同じようにプログラムが異常終了するか、メモリが壊れます。

プロセッサの命令は `extern "asm"` の関数として書きます。本体は命令を書いた
1 つ以上の文字列です。`{name}` は引数のレジスタ、`{result}` は戻り値の
レジスタを表します。

```rw
extern "asm" def read_counter() -> u64:
    "mrs {result}, cntvct_el0"            # aarch64

def main() -> int:
    start = read_counter()
    print(read_counter() >= start)
    return 0
```

| 文字列の中の書き方 | 意味 |
|---|---|
| `{name}`、`{result}` | コンパイラが選ぶレジスタ |
| `{name:x0}` | 指定したレジスタ |
| `{:x9}` | 命令が書き換えるレジスタ `x9` |
| `{{`、`}}` | 波括弧そのもの |

書き換えるレジスタはすべて書いてください。メモリとフラグは書き換えても
かまいませんが、スタックポインタは変更できません。引数と戻り値に使えるのは
整数、`bool`、`ptr[T]` です。x86_64 では、clang のファイルと同じ AT&T 構文で
書きます。このような関数を含むプログラムは、そのプロセッサ用にしか
コンパイルできません。

`rwc build --freestanding` を使うと、カーネルのように OS なしで動くプログラムを
作れます。入口になるのは `extern "c"` で定義した関数です。整数、文字列リテラル、
制御構文、ジェネリクス、ポインタが使えます。レコード、データを持つ enum、
クロージャには、プログラム側で `rw_alloc` 関数を用意する必要があります。リスト、
辞書、f-string、I/O、ファイバーを使うとエラーになります。QEMU で起動する
[例](https://github.com/rwlang-org/rw/tree/main/examples/kernel)があり、
タイマーで切り替わるスレッドの例も含みます。

詳細: [spec 81](../specs/81-extern-c.md)、[spec 129](../specs/129-pointer-memory.md)、
[spec 130](../specs/130-export-c.md)、[spec 131](../specs/131-freestanding.md)、
[spec 132](../specs/132-assembly.md)

### 4.17 ジェネリックな関数

```rw
def map[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    return [f(x) for x in xs]

def first[T](xs: List[T]) -> Option[T]:
    for x in xs:
        return Some(x)
    return None

def main() -> int:
    print(map([1, 2], lambda x: x * 10))     # [10, 20]
    print(map([1, 2], lambda x: str(x)))     # ["1", "2"]
    print(first(["a", "b"]))                 # Some("a")
    return 0
```

- トップレベル関数の名前の後の `[T, U]` で型パラメータを宣言します。引数・
  戻り値・本体で型として使えます。
- 呼び出しでは型を書きません。引数から決まり、決まらなければ結果に期待される
  型から決まります（`x: Option[int] = first([])`）。どちらからも決まらなければ
  エラーです。
- 型パラメータはどんな型にもなりうるので、`T` 型の値にできるのは、保存する・
  渡す・返すことだけです。`==` や `print` などが必要なら、trait
  （[4.18](#418-trait)）を指定するか、関数を引数で受け取ります。
- ジェネリックな関数を値として使うには、文脈が Callable 型を与える必要があります
  （`f: Callable[[int], List[int]] = one`）。
- メソッドと入れ子の関数は、独自の型パラメータを持てません。
- 使われた型の組ごとに 1 回ずつコンパイルするので、呼び出しのコストは普通の関数と
  同じです。

詳細: [spec 108](../specs/108-generic-functions.md)

### 4.18 trait

```rw
trait Shape:
    def area(self) -> float

    def describe(self) -> string:            # 既定の実装  
        return f"area {self.area()}"

class Square:
    side: float

impl Shape for Square:
    def area(self) -> float:
        return self.side * self.side

def total[T: Shape](shapes: List[T]) -> float:
    sum = 0.0
    for s in shapes:
        sum += s.area()
    return sum

def main() -> int:
    print(Square(2.0).describe())            # area 4
    print(total([Square(1.0), Square(2.0)])) # 5
    return 0
```

- `trait` はメソッドの一覧です。どのメソッドも `self` を取ります。本体のない
  メソッドはすべての `impl` が実装しなければならず、本体のあるものは既定の実装に
  なります。`Self` は trait を実装する型です。
- `impl Trait for Type:` は、同じシグネチャのメソッドを型に与えます。型はレコード、
  enum のほか、`int` や `List[int]` などでも構いません。trait か型のどちらかを
  定義したモジュールに書きます。
- `[T: Shape]` は `Shape` を実装する型だけを受け付けます。`[T: Shape + Show]` は
  両方を求めます。関数の中の `x.area()` は、`T` になった型のメソッドを呼びます。
- 次の trait は組み込みです。型を構成するものがすべて持っていれば、その型も
  持ちます。自分で実装することはできません。

| trait | できること | 持つ型 |
|---|---|---|
| `Eq` | `==`、`!=`、`in`、`assert_eq` | 比較できる型（[3.13](#313-等値順序print)） |
| `Ord` | `<`、`<=`、`>`、`>=` と `Eq` | 数値、`string` |
| `Show` | `print`、`str`、f 文字列 | 表示できる型 |
| `Hashable` | Dict のキー、と `Eq` | 整数、`bool`、`string`、それらの enum とタプル |

- trait は型ではありません。円と正方形を混ぜた `List[Shape]` は作れないので、
  enum を使ってください。

詳細: [spec 109](../specs/109-traits.md)

### 4.19 ジェネリックなレコードと enum

```rw
class Stack[T]:
    items: List[T]

    def push(self, x: T) -> void:
        self.items = list_push(self.items, x)

enum Tree[T]:
    Leaf
    Node(Tree[T], T, Tree[T])

def size[T](t: Tree[T]) -> int:
    return match t:
        case Tree.Leaf: 0
        case Tree.Node(left, _, right): size(left) + 1 + size(right)

def main() -> int:
    s: Stack[int] = Stack([])
    s.push(3)
    print(s)                                            # Stack(items=[3])
    print(size(Tree.Node(Tree.Leaf, "a", Tree.Leaf)))   # 1
    return 0
```

- クラスや enum の名前の後の `[T]` で型パラメータを宣言します。規則と trait の
  指定は関数と同じです（`class Index[K: Hashable, V]:`）。メソッドの中でも使えます。
- 型として書くときは型引数が必要です（`Stack[int]`、`Tree[string]`）。`Stack[int]` と
  `Stack[string]` は別の型です。
- 値を作るときと静的メソッドを呼ぶときは、型引数を書きません。ジェネリックな関数の
  呼び出しと同じように決まります。`Stack([])` や `Tree.Leaf` だけでは `T` が
  決まらないので、引数、型を宣言した変数、フィールド、`==` の相手など、型の分かる
  場所で使います。
- パターンにも型引数は書きません（`case Tree.Node(left, x, right):`）。
- `impl` の対象は 1 つの型です（`impl Shape for Stack[int]:`）。

詳細: [spec 115](../specs/115-generic-types.md)

---

## 5. 式と演算子

### 5.1 優先順位

下にいくほど強く結合します。

| 順位 | 演算子 | 結合 |
|---|---|---|
| 1 | `lambda ...: ...` | — |
| 2 | `a if cond else b` | 右結合 |
| 3 | `or` | 左結合 |
| 4 | `and` | 左結合 |
| 5 | `not` | 前置 |
| 6 | `==` `!=` `<` `<=` `>` `>=` `in` `not in` | 非結合（1 つの式に 1 つだけ） |
| 7 | `\|` | 左結合 |
| 8 | `^` | 左結合 |
| 9 | `&` | 左結合 |
| 10 | `<<` `>>` | 左結合 |
| 11 | `+` `-` | 左結合 |
| 12 | `*` `/` `%` | 左結合 |
| 13 | 単項 `-` `~`、`await`、`spawn` | 前置 |
| 14 | 呼び出し `f(...)`、インデックス `x[i]`、スライス `x[a:b]`、フィールド `x.f`、`x?` | 左結合 |

ビット演算子は比較より強く結合します（Python と同じで、C とは異なります）。
`x & 1 == 1` は `(x & 1) == 1` です。比較の連鎖 `a < b < c` は構文エラー
なので、`a < b and b < c` と書きます。`**` はありません。`x * x` か、`float` なら
`pow(x, y)` を使います。

### 5.2 算術演算子

| 演算子 | オペランド | 結果 |
|---|---|---|
| `+` `-` `*` `/` `%` | 同じ整数型同士、または `float` 同士 | オペランドの型 |
| `+` | `string` 同士、または `Bytes` 同士 | 連結した値 |
| 単項 `-` | 符号付き整数型または `float` | 同じ型 |

整数演算の詳細は [3.2](#32-intfloatbool) を見てください。

詳細: [spec 42](../specs/42-checked-division.md)

### 5.3 比較演算子

結果は `bool` です。使える型は [3.13](#313-等値順序print) の表のとおりで、
両辺は同じ型でなければなりません。

`x in c` は `c` に `x` が含まれるかを調べます。`x not in c` はその否定です。

| `c` | 真になる条件 |
|---|---|
| `List[T]` | `x` と等しい要素がある。`T` は `==` を使える型に限る。先頭から順に探す |
| `Dict[K, V]` | `x` がキーにある |
| `string` | `x` が部分文字列である。`""` はどの文字列にも含まれる |
| `Bytes` | `u8` の値 `x` のバイトがある |

```rw
if ext not in ["png", "jpg"] and "/" in path:
    return None
```

詳細: [spec 89](../specs/89-in-operator.md)

### 5.4 ビット演算子

`&`、`|`、`^`、`<<`、`>>`、単項 `~` は整数型に使え、両辺は同じ型です。
`>>` は符号付き型では算術シフト（符号を保つ）、符号なし型では論理シフトです。
シフト量が 0 から ビット数−1（`int` なら 0–63）の範囲外の場合の結果は
未規定です。

### 5.5 論理演算子

`and`、`or`、`not` は `bool` だけを取り、`bool` を返します。`and` と `or` は
短絡評価です。

### 5.6 条件式

`then if cond else els` は `cond`（`bool`）が真なら `then`、偽なら `els` を
評価します。評価されるのは選ばれた側だけです。両方の枝は同じ型でなければ
ならず、それが式全体の型になります。右結合なので
`a if p else b if q else c` は `a if p else (b if q else c)` です。
場合が 3 つ以上あるなら、`match` を値として使えます（[4.10](#410-match)）。

詳細: [spec 14](../specs/14-ternary-expr.md)

### 5.7 インデックスとスライス

| 式 | 対象 | 結果 |
|---|---|---|
| `xs[i]` | `List[T]` | `T`。負の `i` は末尾から。範囲外は実行時エラー |
| `s[i]` | `string` | 1 バイトの `string`。負の `i` は末尾から。範囲外は実行時エラー |
| `b[i]` | `Bytes` | `u8`。負の `i` は末尾から。範囲外は実行時エラー |
| `d[k]` | `Dict[K, V]` | `V`。キーがなければ実行時エラー |
| `t[n]` | タプル | n 番目の要素。`n` は整数リテラル（負も可） |
| `xs[a:b]` | `List[T]` | 新しい `List[T]` |
| `s[a:b]` | `string` | `string`（コピーしない） |
| `b[a:b]` | `Bytes` | `Bytes`（コピーしない） |

スライスの境界はどちらも省略でき、負の値は末尾から数え、範囲外は
`[0, len]` に丸められます（Python と同じ）。ステップ（`[::2]`）はありません。

### 5.8 呼び出し

| 形 | 意味 |
|---|---|
| `f(args)` | 同じモジュールの関数、`from` で取り込んだ関数、組み込み関数、レコードのコンストラクタ、関数値を持つローカル変数 |
| `mod.f(args)` | import したモジュールの関数、または `mod.Class(...)` |
| `x.m(args)` | メソッド呼び出し、または関数値のフィールドの呼び出し |
| `expr(args)` | 関数値を返す式の呼び出し（`pick()(x)`） |

関数値を持つローカル変数は、同じ名前の関数や組み込み関数より優先されます。
ローカル変数は、同じ名前のモジュール修飾子より優先されます。

### 5.9 f-string

[2.6](#26-リテラル) を見てください。

### 5.10 型変換

| 呼び出し | 受け付ける型 | 結果 |
|---|---|---|
| `int(x)`、`u8(x)`、… `u64(x)` | 整数型, `float`, `bool` | 他の整数型はビット列を保って切り詰めまたは拡張、`float` は 0 方向に切り捨て、`bool` は 0 / 1。NaN や範囲外の `float` の結果は未規定 |
| `float(x)` | 整数型, `float` | `float` |
| `str(x)` | 整数型, `float`, `bool`, `string`, 複合型 | 10 進表記、最短の往復表記、`"true"` / `"false"`、そのまま、[3.13](#313-等値順序print) の表記 |

文字列からの変換は失敗しうるので `Option` を返す関数を使います:
`str_to_int(s)`、`str_to_float(s)`。

詳細: [spec 26](../specs/26-conversions.md)、[spec 80](../specs/80-sized-integers.md)

### 5.11 オーバーフローを扱う演算

`+`、`-`、`*` は、どのビルドでも常に折り返します。オーバーフローを別の形で
扱う組み込み関数が 2 種類あります。2 つの引数は同じ整数型 `T` で、リテラルの
型は演算子の場合と同じように決まります。

| 呼び出し | 結果 |
|---|---|
| `checked_add(a, b)`、`checked_sub(a, b)`、`checked_mul(a, b)` | `Option[T]`。正確な結果の `Some`。`T` に収まらなければ `None` |
| `saturating_add(a, b)`、`saturating_sub(a, b)`、`saturating_mul(a, b)` | `T`。正確な結果。収まらなければ `T` の最小値と最大値のうち近いほう |

```rw
def total(prices: List[int]) -> Option[int]:
    sum = 0
    for p in prices:
        sum = checked_add(sum, p)?
    return Some(sum)

level: u8 = saturating_add(250, 10)     # 255
```

詳細: [spec 83](../specs/83-overflow-arithmetic.md)

---

## 6. 並行処理

rw の並行処理の単位はファイバー（スタックを持つ軽量スレッド）です。
ファイバーは `RW_WORKERS` 個のワーカースレッド上で M:N スケジューリングされ、
並列に実行されます。`main` はファイバーではなくメインスレッドで動きます。
スケジューラ、ネットポーラ、I/O の扱いの詳細は
[ランタイムのドキュメント](../runtime.md) と [spec 05](../specs/05-fibers.md)、
[spec 06](../specs/06-scheduler-mn.md) を見てください。

### 6.1 spawn と await

```rw
def work(n: int) -> int:
    return n * n

def say(msg: string) -> void:
    print(msg)

def main() -> int:
    f: Future[int] = spawn work(7)
    print(await f)          # 49
    g = spawn say("hi")
    await g                 # Future[void]
    spawn say("detached")   # 文として書くと切り離される
    sleep(10)
    return 0
```

- `spawn f(args)` は引数をその場で評価し、`f` を新しいファイバーで実行して
  `Future[R]` を返します。`f` に書けるのは、ユーザー定義関数（`mod.f` も可）、
  メソッド（`spawn obj.m(args)`）、クロージャを含む関数値です。組み込み関数と
  コンストラクタは起動できません。
- 引数と戻り値の型に制限はありません。`parse(s: string) -> Result[int, string]`
  に対する `spawn parse(s)` は `Future[Result[int, string]]` です。
- 関数とメソッドでは、キーワード引数と既定値が使えます。
- 関数に非同期の印は付けません。どの関数も待つことができ、`await` は `main` を
  含めてどこでも使えます（[spec 112](../specs/112-colorless-functions.md)）。
- `await e` は `Future[T]` の完了を待って `T` を返します。ファイバーの中では
  そのファイバーだけが待ち（ワーカーは他のファイバーを実行します）、
  メインスレッドではブロックします。1 つの `Future` を `await` できるのは
  1 回だけです。
- **切り離し（detach）**: `spawn` を式文として書き、`Future` を捨てた
  ファイバーは切り離され、終了するとすぐに回収されます。`Future` を変数に
  入れたまま `await` しなければ、そのファイバーの資源は解放されません。
- `main` が戻るとプロセスは終了し、実行中のファイバーは待たれません。

詳細: [spec 19](../specs/19-fiber-lifecycle.md)、[spec 86](../specs/86-spawn-any-call.md)

### 6.2 await_all と await_any

```rw
def slow(ms: int) -> int:
    sleep(ms)
    return ms

def main() -> int:
    futs: List[Future[int]] = [spawn slow(30), spawn slow(1)]
    i, v = await_any(futs)
    print(f"{i} finished first with {v}")
    print(await futs[0])
    more: List[Future[int]] = [spawn slow(2), spawn slow(3)]
    print(len(await_all(more)))
    return 0
```

- `await_all(fs: List[Future[T]]) -> List[T]`: すべてを待ち、結果をリストの
  順に返します。
- `await_any(fs: List[Future[T]]) -> tuple[int, T]`: 最初に終わった
  `Future` のインデックスと値を返します。他の `Future` は動き続け、後で
  `await` できます。空のリストは実行時エラーです。
- どちらも `Future[void]` には使えません。

詳細: [spec 45](../specs/45-await-all-any.md)

### 6.3 チャネル

```rw
def producer(ch: Channel[int]) -> void:
    for i in range(3):
        chan_send(ch, i)
    chan_close(ch)

def main() -> int:
    ch: Channel[int] = chan_new(1)
    spawn producer(ch)
    for v in ch:
        print(v)
    return 0
```

- `chan_new(capacity)` は期待型から要素の型を決めます。容量 0 はランデブー
  （受信者が受け取るまで送信が待つ）、N は N 個までバッファします。
- `chan_send(ch, v)` は満杯の間ブロックします。閉じたチャネルへの送信は
  実行時エラーです。
- `chan_recv(ch) -> Option[T]` は値が届くまでブロックします。閉じた後も
  バッファの値は届き、尽きると `None` を返します。
- `for v in ch:` は閉じられて空になるまで受信します。`len(ch)` はバッファ
  中の値の数です。
- ブロックするとファイバーは待機状態になり、ワーカーは他を実行します。
  メインスレッドからも送受信できます。待つ時間を限るには、`select` で
  `timeout` を使います。

`select` は複数の送受信を同時に待ち、最初に可能になったものを 1 つだけ行って、
その腕を実行します。

```rw
def worker(jobs: Channel[int], quit: Channel[int]) -> int:
    done = 0
    while true:
        select:
            case chan_recv(jobs) as job:
                match job:
                    case Some(n):
                        done += n
                    case None:
                        return done
            case chan_recv(quit):
                return done
    return done
```

- `case chan_recv(ch) as name:` は受信します。`name` は `chan_recv(ch)` が
  返すのと同じ `Option[T]` で、チャネルが閉じて空になると `None` です。
  `as name` は省略できます。
- `case chan_send(ch, v):` は `v` を送信します。別の腕が実行されたときは、何も
  送信されていません。閉じたチャネルでは `chan_send` と同じく実行時エラーです。
- `case timeout(ms):` は、`ms` ミリ秒の間ほかの腕がどれも実行できなかったときに
  実行します。`ms <= 0` なら待ちません。書けるのは 1 つまでです。
- 最後に `case _:` を置くと、実行できる送受信がないときにその腕を実行
  します。この場合 `select` は待たないので、`timeout` とは併用できません。
- 複数の腕が実行できるときは、送信と受信の区別なくランダムに 1 つ選びます。
  要素の型が異なるチャネルを混ぜてもかまいません。
- すべての腕のチャネル、値、タイムアウトを、最初に上から順に評価します。
- 閉じたチャネルは常に受信できる状態なので、ループで選び続けると毎回
  `None` が返ります。
- `select` はキーワードではなく、`select:` だけの行が文の始まりになります。

```rw
def send_within(ch: Channel[int], v: int, ms: int) -> bool:
    select:
        case chan_send(ch, v):
            return true
        case timeout(ms):
            return false

def main() -> int:
    ch: Channel[int] = chan_new(1)
    print(send_within(ch, 1, 10))    # true
    print(send_within(ch, 2, 10))    # false: バッファが満杯
    return 0
```

詳細: [spec 44](../specs/44-channels.md)、[spec 78](../specs/78-select.md)、
[spec 103](../specs/103-select-send-timeout.md)

### 6.4 Mutex、RWLock、CondVar

```rw
class Counter:
    n: int

def bump(c: Counter, m: Mutex) -> void:
    for i in range(1000):
        with m:
            c.n += 1

def main() -> int:
    c = Counter(0)
    m = mutex_new()
    fs: List[Future[void]] = [spawn bump(c, m), spawn bump(c, m)]
    for f in fs:
        await f
    print(c.n)    # 2000
    return 0
```

- `mutex_new()`、`mutex_lock(m)`、`mutex_unlock(m)`、
  `mutex_try_lock(m) -> bool`。`with m:` でロックとアンロックを対にできます。
- 待つファイバーは待機し、ロックは FIFO 順に渡されます。ロックされていない
  `Mutex` のアンロックは実行時エラーです。再帰ロックはできません。

```rw
class State:
    ready: bool
    mu: Mutex
    changed: CondVar

def wait_until_ready(st: State) -> void:
    mutex_lock(st.mu)
    while not st.ready:
        cond_wait(st.changed, st.mu)    # 待つ間は st.mu を手放す
    mutex_unlock(st.mu)
```

- `RWLock`: `rwlock_new()`、`rwlock_lock_read(l)` / `rwlock_unlock_read(l)`、
  `rwlock_lock_write(l)` / `rwlock_unlock_write(l)`。同時に持てるのは任意
  個の読み手か、1 つの書き手です。待ちは FIFO 順に処理されるので、待って
  いる書き手より後に来た読み手は待たされ、書き手が飢えることはありません。
- `CondVar`: `cond_new()`、`cond_wait(c, m)`、`cond_signal(c)`、
  `cond_broadcast(c)`。`cond_wait` は `Mutex` の `m` をアンロックして通知を
  待ち、戻る前に `m` を再びロックします。条件は `while` ループで確認して
  ください。`cond_signal` は最も長く待っているファイバーを、
  `cond_broadcast` は全員を起こします。待っているものがなければ何もしません。
- 持っていないモードでの `RWLock` のアンロックと、ロックしていない `m` での
  `cond_wait` は実行時エラーです。`with` は `RWLock` を受け付けません。

詳細: [spec 46](../specs/46-mutex.md)、[spec 76](../specs/76-rwlock-condvar.md)

### 6.5 sleep と時計

- `sleep(ms)` は少なくとも `ms` ミリ秒待ちます。ファイバーでは待機状態に
  なり、メインスレッドでは `nanosleep` します。
- `time_ms()` は Unix 時刻（ミリ秒）、`mono_ns()` は経過時間の計測用の
  単調時計（ナノ秒）です。

詳細: [spec 39](../specs/39-sleep-and-clocks.md)

### 6.6 プリエンプション

コンパイラは関数の先頭と各ループの反復の先頭にセーフポイントを入れます。
タイムスライス（`RW_PREEMPT_MS`、既定 10 ms）より長く走り続けたファイバーは、
次のセーフポイントでワーカーを譲ります。C ランタイム内の長い処理や、
ループも呼び出しもない長い直線的なコードは中断されません。メインスレッドは
プリエンプトされません。

詳細: [spec 23](../specs/23-preemption.md)

### 6.7 I/O とファイバー

`read`、`write`、`accept`、`dial` などの I/O はファイバーの中ではそのファイバー
だけを待たせ、ワーカーは止まりません。ソケットと非ブロッキングのパイプは
ネットポーラ（kqueue / epoll）を、通常ファイルなどブロッキングの fd は
スレッドプール（`RW_AIO_THREADS`）を使います。`last_error()` の値は
ファイバーごとに保持されます。

詳細: [spec 12](../specs/12-netpoller-tcp.md)、[spec 16](../specs/16-async-file-io.md)、
[spec 25](../specs/25-blocking-fd-offload.md)、[spec 51](../specs/51-io-errors.md)、
[spec 53](../specs/53-io-timeouts.md)

### 6.8 キャンセルとタイムアウト

```rw
def worker() -> int:
    n = 0
    while not cancelled():
        sleep(10)
        n += 1
    return n                    # 止めるよう頼まれたときに返す値

def main() -> int:
    f = spawn worker()
    match await_timeout(f, 100):
        case Some(n):
            print(n)
        case None:
            cancel(f)           # 止めるよう頼み、
            print(await f)      # その結果を受け取る
    return 0
```

- `cancel(f)` はファイバーに停止を頼み、すぐに戻ります。キャンセルは協調的
  です。ファイバーは `cancelled()` を確認して普通に return するので、`defer`
  も実行され、`await f` はその戻り値を返します。`sleep` や I/O で待っている
  ファイバーが気付くのは、次に `cancelled()` を確認したときです。
- `await_timeout(f, ms) -> Option[T]` は、`f` が `ms` ミリ秒以内に終われば
  `Some(await f)`、終わらなければ `None` です。`None` のとき `f` はそのまま
  残り、あとで await したり、再び待ったり、キャンセルしたりできます。
  `Future[void]` には使えません。
- `is_done(f) -> bool` は、待たずに `f` が終わったかどうかを返します。
- メインスレッドでは `cancelled()` は常に `false` です。

詳細: [spec 82](../specs/82-cancel-timeout.md)

---

## 7. モジュールと import

### 7.1 import の書き方

```rw
import geo                          # geo.f(...), geo.Vec(...), geo.PI
import geo as g                     # g.f(...)
import shapes.geo as sg             # 依存 shapes のモジュール geo（7.2）
from geo import Vec, area as circle_area, PI
```

- `import m` はモジュール `m` を読み込み、`m.f(...)`、`m.Class(...)`、
  型 `m.Class` と `m.Alias`、定数 `m.NAME`、関数値 `m.f` を使えるようにします。
- `import m as a` は修飾子を `a` にします。同じ修飾子を 2 回使うとエラーです。
- `from m import x [as y], ...` は関数、クラス、列挙型、型エイリアス、定数を
  修飾なしの名前で取り込みます。取り込んだ名前が同じモジュールの
  関数・型・組み込み関数・他の取り込み名と衝突するとエラーです。
- `import` はモジュールの先頭、`def` / `type` / `class` / `enum` / 定数より前に書きます。
- 名前空間はモジュールごとに分かれ、別のモジュールに同じ名前の関数が
  あっても衝突しません。
- 取り込んだモジュールで起きたエラーは、そのモジュールのファイル名と行で
  報告されます。
- 定義の前に `pub` を書くと、他のモジュールから使えるようになります。`pub` が 1 つも
  ないモジュールでは、すべての名前を使えます。`pub` が 1 つでもあるモジュールと、
  ディレクトリのモジュール（[7.3](#73-複数ファイルのモジュール)）では、`pub` の付いた名前だけを
  使えます。`pub` は関数、型、`extern`、定数の前に書き、`impl` と `import` には
  付けられません。使える型のフィールドとメソッドは、すべて使えます。

### 7.2 探索パス

`import foo` は次の順に `foo.rw` を探します。

1. エントリファイルと同じディレクトリ
2. `rw.toml` があれば、プロジェクトのルート
3. 標準ライブラリのディレクトリ（リポジトリの `stdlib/`、環境変数
   `RW_STDLIB` で変更可能）

最初に見つかったものを使うので、同名ならローカルのモジュールが標準ライブラリ
より優先されます。どの場所でも、`foo` はディレクトリでも構いません
（[7.3](#73-複数ファイルのモジュール)）。見つからなければ、探したパスをすべて示してエラーになります。

**プロジェクトのマニフェスト**: エントリファイルのディレクトリから上に向かって
最初に見つかる `rw.toml` が、プロジェクトのルートを示します。

```toml
[package]
name = "myapp"
rw = ">=0.1.1"                       # 省略可。対応するコンパイラ

[dependencies]
shapes = { path = "../shapes" }      # このファイルからの相対パス
other = { git = "https://github.com/someone/other", tag = "v1.0.0" }   # rwc add で追加
```

これで `examples/demo.rw` や `tests/test_geo.rw` からルートの `geo.rw` を
import できます。サブディレクトリは探しません。

**パッケージ**: プロジェクト、それぞれの依存、標準ライブラリは、別々の
パッケージです。`import shapes.geo` や `from shapes.geo import area` は、依存
`shapes` の `geo.rw` を取り込み、モジュールは `geo` という名前で使います。依存の
中の import は、その依存と標準ライブラリだけを探すので、パッケージが違えば同じ
名前のモジュールがあっても構いません。import できるのは、自分の `rw.toml` に
書いた依存だけです。

`git` の依存は `rwc fetch` で取得し、正確なコミットを `rw.lock` に記録します。
どちらのファイルもコミットしてください。1 つのプログラムで使うのは、リポジトリ
ごとに 1 つの版だけです。依存どうしの指定が食い違うときは、プロジェクト自身の
`rw.toml` で決めます。

詳細: [spec 105](../specs/105-project-manifest.md)、[spec 106](../specs/106-package-namespaces.md)、
[spec 107](../specs/107-git-dependencies.md)

### 7.3 複数ファイルのモジュール

`import geometry` は、ディレクトリ `geometry/` も探します。その直下にあるすべての
`.rw` ファイルが、1 つのモジュールになります。

```rw
# geometry/point.rw
pub class Point:
    x: float
    y: float

# geometry/shape.rw
pub def width(a: Point, b: Point) -> float:
    return distance(a.x, b.x)

def distance(a: float, b: float) -> float:      # geometry/ のファイルだけで使える
    return b - a if b > a else a - b
```

- ファイルどうしは、`pub` の有無によらず、import なしで互いの名前を使えます。1 つの
  ファイルに書いた import は、すべてのファイルで使えます。2 つのファイルで同じ名前を
  定義することはできません。
- 他のモジュールから使えるのは、`pub` の付いた名前だけです。
- テストファイル（`test_*.rw`、`*_test.rw`）とサブディレクトリは、モジュールに
  含まれません。`rw.toml` のあるディレクトリは独立したプロジェクトで、モジュールには
  なりません。
- `geometry.rw` と `geometry/` が並んでいるとエラーです。
- エントリファイルは、つねに 1 ファイルのモジュールです。

詳細: [spec 117](../specs/117-directory-modules.md)

### 7.4 規則

- 取り込まれるモジュールは `main` を定義してはいけません。
- 循環 import（エントリファイル自身や自分自身の import を含む）はエラー
  です。エラーメッセージに循環の経路が表示されます。
- 1 つのモジュールは何度 import されても 1 回だけ読み込まれます。

### 7.5 標準ライブラリ

`stdlib/` には rw で書かれた次のモジュールがあります。各モジュールの API は
[標準ライブラリのドキュメント](../stdlib.md) を見てください。

| モジュール | 内容 | 仕様 |
|---|---|---|
| `bufio` | バッファ付きリーダ（`read_line`、`read_until`、`read_exact`） | [spec 54](../specs/54-stdlib-bufio.md) |
| `json` | JSON の解析と出力 | [spec 58](../specs/58-json.md) |
| `path` | POSIX パス文字列の操作 | [spec 59](../specs/59-fs-path.md) |
| `fs` | ファイルとディレクトリの操作 | [spec 59](../specs/59-fs-path.md) |
| `log` | レベル付きログ | [spec 60](../specs/60-log.md) |
| `process` | 子プロセス | [spec 61](../specs/61-process.md) |
| `url` | パーセントエンコーディングとクエリ文字列 | [spec 62](../specs/62-url-web-requests.md) |
| `template` | Mustache 風テンプレート | [spec 66](../specs/66-template.md) |

詳細: [spec 17](../specs/17-namespaced-imports.md)、[spec 54](../specs/54-stdlib-bufio.md)

---

## 8. 組み込み関数リファレンス

組み込み関数は 109 個あります。すべて修飾なしで呼び、キーワード引数は
使えず、値として取り出すこともできません。表の `T`、`K`、`V` は任意の型
（`void` を除く）を表します。

I/O 系の関数が返す「ハンドル」は `int` です。現在は OS の fd ですが、
不透明な値として扱ってください。失敗すると多くの関数は -1（`read` は空の
`Bytes`）を返し、`last_error()` に原因を残します（[9.3](#93-io-エラーlast_error)）。

### 8.1 出力・汎用

| 関数 | 説明 |
|---|---|
| `print(x: T) -> void` | 値と改行を標準出力に書く。`float` は `%g`。`T` に使える型は [3.13](#313-等値順序print) |
| `len(x: string \| Bytes \| List[T] \| Dict[K, V] \| Channel[T]) -> int` | バイト数、要素数、エントリ数、チャネルのバッファ中の値の数 |
| `assert_eq(a: T, b: T) -> void` | `T` は `==` と `str()` の両方が使える型（[3.13](#313-等値順序print)）。異なれば位置と両辺を標準エラー出力に書いて終了ステータス 1 で終わる |
| `panic(msg: string) -> Never` | `rw: panic in <関数> (line N): <msg>` を標準エラー出力に書き、終了ステータス 1 で終わる。プログラムが対処できないエラーに使う。`defer` は実行されない |

### 8.2 型変換

| 関数 | 説明 |
|---|---|
| `int(x: int \| float \| bool) -> int` | `float` は 0 方向に切り捨て、`bool` は 0 / 1 |
| `float(x: int \| float) -> float` | |
| `str(x: T) -> string` | `float` は最短の往復表記。使える型は `print` と同じ |

### 8.3 文字列

インデックスと長さはすべてバイト単位です。「空白」は ASCII の空白
（空白、`\t`、`\n`、`\r`、`\v`、`\f`）です。

| 関数 | 説明 |
|---|---|
| `str_find(s: string, sub: string) -> int` | 最初に現れる位置。なければ -1。`sub` が空なら 0 |
| `str_rfind(s: string, sub: string) -> int` | 最後に現れる位置。なければ -1。`sub` が空なら `len(s)` |
| `str_slice(s: string, start: int, end: int) -> string` | バイト `[start, end)`。両端は `[0, len(s)]` に丸め、`start >= end` なら `""`。負の値は末尾からではない |
| `str_starts_with(s: string, prefix: string) -> bool` | |
| `str_ends_with(s: string, suffix: string) -> bool` | |
| `str_contains(s: string, sub: string) -> bool` | `sub in s` と同じ |
| `str_split(s: string, sep: string) -> List[string]` | `sep` で区切る。`"a,,b"` は `["a", "", "b"]`。`sep` が空なら `[s]` |
| `str_join(parts: List[string], sep: string) -> string` | 間に `sep` を挟んで連結 |
| `str_strip(s: string) -> string` | 前後の空白を除く |
| `str_lstrip(s: string) -> string` | 先頭の空白を除く |
| `str_rstrip(s: string) -> string` | 末尾の空白を除く |
| `str_replace(s: string, old: string, new: string) -> string` | 重ならない `old` をすべて左から置換。`old` が空なら `s` |
| `str_lower(s: string) -> string` | ASCII 英字を小文字に |
| `str_upper(s: string) -> string` | ASCII 英字を大文字に |
| `str_from_int(n: int) -> string` | 10 進表記（`str(n)` と同じ） |
| `str_to_int(s: string) -> Option[int]` | 省略可能な `-` と 1 つ以上の数字だけからなれば値。空、空白、`+`、余分な文字、オーバーフローは `None` |
| `str_to_float(s: string) -> Option[float]` | `strtod` の構文で解析。余りがある、または先頭が空白なら `None` |
| `byte_at(s: string, i: int) -> int` | 位置 `i` のバイト（0–255）。範囲外は -1 |
| `chr(cp: int) -> string` | コードポイント `cp` の UTF-8 表現。不正な値（負、サロゲート、U+10FFFF 超）は U+FFFD |
| `str_from_byte(b: int) -> string` | `b` の下位 8 ビットからなる 1 バイトの文字列 |

詳細: [spec 18](../specs/18-string-search.md)、[spec 28](../specs/28-string-builtins.md)、
[spec 55](../specs/55-string-extras.md)、[spec 58](../specs/58-json.md)、
[spec 62](../specs/62-url-web-requests.md)

### 8.4 Bytes

| 関数 | 説明 |
|---|---|
| `bytes_from_str(s: string) -> Bytes` | 同じバイト列の `Bytes` |
| `str_from_bytes(b: Bytes) -> string` | 同じバイト列の `string`（UTF-8 の検査はしない） |
| `bytes_from_list(xs: List[u8]) -> Bytes` | 要素を並べた `Bytes` |
| `list_from_bytes(b: Bytes) -> List[u8]` | 各バイトのリスト |

### 8.5 リスト

| 関数 | 説明 |
|---|---|
| `list_new() -> List[T]` | 空のリスト。`T` は期待型から（なければ `int`） |
| `list_push(xs: List[T], v: T) -> List[T]` | `v` を末尾に加えた新しいリスト。`xs` は変わらない |
| `list_at(xs: List[T], i: int) -> T` | `i` 番目の要素。`i < 0` または範囲外は実行時エラー（負のインデックスは使えない） |
| `list_at_opt(xs: List[int], i: int) -> Option[int]` | 範囲外なら `None`。`List[int]` 専用 |
| `enumerate(xs: List[T] \| string \| Bytes) -> List[tuple[int, T]]` | 各要素と 0 からの添字。`string` の要素は 1 バイトの文字列、`Bytes` の要素は `u8` |
| `zip(xs, ys, ...) -> List[tuple[...]]` | 2 つ以上のリスト、文字列、`Bytes` の、同じ位置の要素。最も短いものに合わせる |

### 8.6 辞書

| 関数 | 説明 |
|---|---|
| `dict_new() -> Dict[K, V]` | 空の辞書。型は期待型から（なければエラー） |
| `dict_get(d: Dict[K, V], k: K) -> Option[V]` | 値、なければ `None` |
| `dict_has(d: Dict[K, V], k: K) -> bool` | `k in d` と同じ |
| `dict_remove(d: Dict[K, V], k: K) -> bool` | 削除する。あったら `true` |
| `dict_keys(d: Dict[K, V]) -> List[K]` | キーを挿入順に |
| `dict_values(d: Dict[K, V]) -> List[V]` | 値を挿入順に |
| `dict_items(d: Dict[K, V]) -> List[tuple[K, V]]` | キーと値（挿入順） |

### 8.7 数学

| 関数 | 説明 |
|---|---|
| `sqrt(x: float) -> float` | 平方根 |
| `floor(x: float) -> float` | 切り下げ |
| `ceil(x: float) -> float` | 切り上げ |
| `exp(x: float) -> float` | e の x 乗 |
| `log(x: float) -> float` | 自然対数 |
| `sin(x: float) -> float` | 正弦（ラジアン） |
| `cos(x: float) -> float` | 余弦（ラジアン） |
| `fabs(x: float) -> float` | 絶対値 |
| `pow(x: float, y: float) -> float` | x の y 乗 |

`int` を渡すときは `float(n)` で変換します。

`T` は任意の整数型です（[5.11](#511-オーバーフローを扱う演算)）。

| 関数 | 説明 |
|---|---|
| `checked_add` / `checked_sub` / `checked_mul` `(a: T, b: T) -> Option[T]` | 正確な結果。収まらなければ `None` |
| `saturating_add` / `saturating_sub` / `saturating_mul` `(a: T, b: T) -> T` | 正確な結果を `T` の範囲に丸めた値 |

### 8.8 時間

| 関数 | 説明 |
|---|---|
| `sleep(ms: int) -> void` | 少なくとも `ms` ミリ秒待つ |
| `time_ms() -> int` | Unix 時刻（ミリ秒） |
| `mono_ns() -> int` | 単調時計（ナノ秒） |

### 8.9 乱数

| 関数 | 説明 |
|---|---|
| `rand_int(lo: int, hi: int) -> int` | `[lo, hi]`（両端を含む）の一様乱数。`lo > hi` は実行時エラー |
| `rand_float() -> float` | `[0, 1)` の一様乱数 |
| `rand_seed(s: int) -> void` | 以後の `rand_int` / `rand_float` の系列を再現可能にする |
| `rand_bytes(n: int) -> Bytes` | OS の暗号論的乱数から `n` バイト。秘密の値にはこれを使う |

詳細: [spec 43](../specs/43-random.md)

### 8.10 並行処理

| 関数 | 説明 |
|---|---|
| `await_all(fs: List[Future[T]]) -> List[T]` | すべて待ち、結果をリスト順に |
| `await_any(fs: List[Future[T]]) -> tuple[int, T]` | 最初に終わったもののインデックスと値。空は実行時エラー |
| `chan_new(capacity: int) -> Channel[T]` | 型は期待型から。容量 0 はランデブー。負は実行時エラー |
| `chan_send(ch: Channel[T], v: T) -> void` | 満杯ならブロック。閉じていれば実行時エラー |
| `chan_recv(ch: Channel[T]) -> Option[T]` | 届くまでブロック。閉じて空なら `None` |
| `chan_close(ch: Channel[T]) -> void` | チャネルを閉じる |
| `mutex_new() -> Mutex` | |
| `mutex_lock(m: Mutex) -> void` | 取得できるまで待つ（FIFO） |
| `mutex_unlock(m: Mutex) -> void` | ロックされていなければ実行時エラー |
| `mutex_try_lock(m: Mutex) -> bool` | 待たずに取得を試みる |
| `rwlock_new() -> RWLock` | |
| `rwlock_lock_read(l: RWLock) -> void` | 書き手が持っておらず、先に待ってもいなくなるまで待つ（FIFO） |
| `rwlock_unlock_read(l: RWLock) -> void` | 読み取りロックされていなければ実行時エラー |
| `rwlock_lock_write(l: RWLock) -> void` | 誰も持っていなくなるまで待つ（FIFO） |
| `rwlock_unlock_write(l: RWLock) -> void` | 書き込みロックされていなければ実行時エラー |
| `cond_new() -> CondVar` | |
| `cond_wait(c: CondVar, m: Mutex) -> void` | `m` をアンロックして通知を待ち、`m` を再びロックする |
| `cond_signal(c: CondVar) -> void` | 最も長く待っているファイバーを起こす（いれば） |
| `cond_broadcast(c: CondVar) -> void` | 待っているファイバーを全員起こす |

### 8.11 OS

| 関数 | 説明 |
|---|---|
| `os_args() -> List[string]` | コマンドライン引数。先頭はプログラム名 |
| `os_getenv(name: string) -> Option[string]` | 未設定なら `None` |
| `os_setenv(name: string, value: string) -> bool` | 上書きで設定。失敗で `false` |
| `os_exit(code: int) -> Never` | 標準出力と標準エラー出力をフラッシュして終了。`defer` は実行されず、ファイバーも待たない |
| `os_getcwd() -> string` | カレントディレクトリ |
| `os_chdir(path: string) -> bool` | 失敗で `false` |
| `signal_wait(names: List[string]) -> string` | 指定したシグナルのどれかが届くまで待ち、その名前を返す |

`signal_wait` が受け付ける名前は `"SIGINT"`、`"SIGTERM"`、`"SIGHUP"`、
`"SIGQUIT"`、`"SIGUSR1"`、`"SIGUSR2"` で、どれも認識できなければすぐ `""` を
返します。一度名前を挙げたシグナルは既定の動作（プロセス終了）を失い、
以後は `signal_wait` でだけ受け取ります。待つ者がいない間に届いたシグナルは
数えられ、後の呼び出しで 1 回ずつ返ります。

詳細: [spec 40](../specs/40-os-api.md)、[spec 57](../specs/57-signals-graceful-shutdown.md)

### 8.12 プロセス

| 関数 | 説明 |
|---|---|
| `proc_start(argv: List[string]) -> List[int]` | `argv[0]` を `PATH` から探して起動し、`[pid, stdin, stdout, stderr]`（親側のパイプのハンドル）を返す。失敗で `[]` |
| `proc_wait(pid: int) -> int` | 終了を待つ。終了ステータス、シグナル N で終わったら `128 + N`、エラーで -1 |
| `proc_kill(pid: int, sig: string) -> int` | シグナルを名前で送る（`"SIGTERM"`、`"SIGKILL"` など）。0、エラーで -1 |

シェルは介在しません。通常は標準ライブラリの `process` モジュールを使います。

詳細: [spec 61](../specs/61-process.md)

### 8.13 ファイルシステム

| 関数 | 説明 |
|---|---|
| `fs_kind(p: string) -> string` | `"file"`、`"dir"`、`"other"`。エラーで `""`。シンボリックリンクはたどる |
| `fs_size(p: string) -> int` | バイト数。エラーで -1 |
| `fs_mtime_ms(p: string) -> int` | 更新時刻（Unix ミリ秒）。エラーで -1 |
| `fs_read_dir(p: string) -> List[string]` | エントリ名をバイト順に。`.` と `..` は含まない |
| `fs_rename(src: string, dst: string) -> int` | 0、エラーで -1 |
| `fs_remove(p: string) -> int` | ファイルか空のディレクトリを削除。0、エラーで -1 |
| `fs_mkdir(p: string) -> int` | モード 0755 で作成。0、エラーで -1 |

詳細: [spec 59](../specs/59-fs-path.md)

### 8.14 I/O

| 関数 | 説明 |
|---|---|
| `read(h: int, max: int) -> Bytes` | 最大 `max` バイト読む。EOF、エラー、タイムアウトで空。EOF では `last_error()` が 0 |
| `write(h: int, b: Bytes) -> int` | 書いたバイト数（一部だけのこともある）。エラーで -1 |
| `write_all(h: int, b: Bytes) -> int` | すべて書く。`len(b)`、エラーで -1（一部は送られているかもしれない） |
| `close(h: int) -> int` | 閉じる。0、エラーで -1。そのハンドルで待っているファイバーは `EBADF` で起こされる |
| `open(addr: string, mode: string) -> int` | `file:///絶対パス` か `:` を含まないパスを開く。`mode` は `"r"`、`"w"`（作成・切り詰め）、`"a"`（作成・追記） |
| `file_open(path: string, mode: string) -> int` | 旧 API。`open` と同じモード |

ハンドル `0`、`1`、`2` は標準入力、標準出力、標準エラー出力です。

詳細: [spec 15](../specs/15-file-io.md)、[spec 50](../specs/50-dial-listen-open.md)、
[spec 52](../specs/52-write-all.md)

### 8.15 ネットワーク

アドレスは `tcp://host:port`、`tls://host:port`、`udp://host:port`、
`unix:///絶対パス` の形式です。
IPv6 は `tcp://[::1]:80` のように角括弧で囲みます。`listen` ではホストを
省略した `tcp://:port` で IPv4 のすべてのインターフェースに、ポート 0 で
空きポートにバインドします。

`tls://` は TCP 上の TLS で、ハンドルは `tcp://` のものと同じように使えます。
`dial` はサーバーの証明書と名前を検証します。`listen` には証明書と秘密鍵が
必要です。どちらも PEM ファイルをオプションで指定します。

```rw
def main() -> int:
    c = dial("tls://www.example.com:443")             # システムの証明書を信頼する
    d = dial("tls://localhost:8443?ca=ca.pem")        # ファイルの証明書を信頼する
    ln = listen("tls://:8443?cert=cert.pem&key=key.pem")
    print(f"{c} {d} {ln}")
    return 0
```

`accept` はハンドシェイクを待ちません。最初の `read` か `write` がハンドシェイク
を行い、そのエラーを返します。`tls://` を使うプログラムの実行には OpenSSL 3 が
必要です。

| 関数 | 説明 |
|---|---|
| `dial(addr: string) -> int` | 接続する（`tcp`、`tls`、`unix`、`udp`）。`udp` は接続済みソケット |
| `dial_timeout(addr: string, ms: int) -> int` | 接続に `ms` ミリ秒の上限を付けた `dial`（名前解決は含まない） |
| `listen(addr: string) -> int` | バインドして待ち受ける（`tcp`、`tls`、`unix` はバックログ 128。`udp` はバインドのみ） |
| `accept(ln: int) -> int` | 次の接続のハンドル（`tcp`、`tls`、`unix`）。エラーで -1 |
| `local_addr(h: int) -> string` | 自分のアドレス（`dial` に渡せる形式）。エラーで `""` |
| `peer_addr(h: int) -> string` | 相手のアドレス。エラーで `""` |
| `recv_from(h: int, max: int) -> tuple[Bytes, string]` | UDP のデータグラム 1 つと送信元 `"udp://ip:port"`。エラーやタイムアウトでは両方空 |
| `send_to(h: int, data: Bytes, addr: string) -> int` | `addr`（`udp://`）にデータグラムを 1 つ送る。送ったバイト数、エラーで -1 |
| `shutdown(h: int, how: string) -> int` | 半クローズ。`how` は `"read"`、`"write"`、`"both"`。0 / -1 |
| `set_nodelay(h: int, on: bool) -> int` | `TCP_NODELAY`。0 / -1 |
| `set_keepalive(h: int, on: bool) -> int` | `SO_KEEPALIVE`。0 / -1 |
| `set_backlog(ln: int, n: int) -> int` | 待ち受けキューの長さ（`n < 1` は `EINVAL`、65535 で頭打ち）。0 / -1 |
| `set_read_timeout(h: int, ms: int) -> void` | `read`、`accept`、`recv_from` 1 回ごとの上限。`ms <= 0` で無効 |
| `set_write_timeout(h: int, ms: int) -> void` | `write`、`write_all`、`send_to` 1 回ごとの上限。`ms <= 0` で無効 |
| `tcp_listen(port: int) -> int` | 旧 API。IPv4 の全インターフェースで待ち受ける |
| `tcp_accept(ln: int) -> int` | 旧 API。`accept` と同じ |

タイムアウトはソケットにだけ効き、`last_error()` は `ETIMEDOUT` になります。
ハンドルを閉じたり、同じ fd 番号で新しいハンドルを作ったりすると解除されます。

詳細: [spec 50](../specs/50-dial-listen-open.md)、[spec 53](../specs/53-io-timeouts.md)、
[spec 56](../specs/56-socket-options.md)、[spec 69](../specs/69-udp.md)、
[spec 127](../specs/127-tls.md)

### 8.16 エラー

| 関数 | 説明 |
|---|---|
| `last_error() -> int` | このファイバーで直前の I/O 系組み込み関数の結果。0 は成功、それ以外は errno 値 |
| `error_name(e: int) -> string` | `"ECONNREFUSED"` などの名前。0 なら `""`、未知の値は `"E<n>"` |
| `error_message(e: int) -> string` | `strerror` の説明文。0 なら `""` |
| `set_last_error(e: int) -> void` | `last_error()` の値を設定する。後始末の `close` などで上書きされた原因を戻すときに使う |

### 8.17 GC

| 関数 | 説明 |
|---|---|
| `gc_collect() -> void` | 今すぐ完全なガベージコレクションを行う |
| `gc_heap_size() -> int` | GC ヒープの大きさ（バイト） |

詳細: [spec 67](../specs/67-garbage-collection.md)

---

## 9. エラーと実行時チェック

rw に例外はありません。失敗しうる操作は `Option` / `Result` か -1 などの
番兵値で結果を返し、回復できない誤りはプロセスを終了させます（パニック）。
パニックを捕まえる手段はありません。`x?` で `None` / `Err` を呼び出し元へ
伝播できます（[3.7](#37-optiont-と-resultt-e)）。この設計の理由と、API ごとに
どの仕組みを使うべきかは [spec 79](../specs/79-error-handling.md) にあります。

### 9.1 コンパイル時のエラー

型の不一致、未定義の名前、引数の数の誤り、`return` の欠落などは
コンパイル時に検出されます。型のエラーは最大 20 件までまとめて報告されます
（[spec 84](../specs/84-multiple-errors.md)）。

### 9.2 実行時チェック

| 状況 | メッセージ（標準エラー出力） | 終わり方 |
|---|---|---|
| `assert` の失敗 | `rw: assertion failed: <メッセージ>` | 終了ステータス 1 |
| `panic(msg)` | `rw: panic in <関数> (line N): <msg>` | 終了ステータス 1 |
| `assert_eq` の失敗 | `rw: assert_eq failed in <関数> (line N)` と両辺 | 終了ステータス 1 |
| 整数の 0 除算（`/`、`%`） | `rw: assertion failed: division by zero in <関数> (line N)` | 終了ステータス 1 |
| `INT64_MIN / -1`（符号付き型の最小値 / -1） | `rw: assertion failed: integer overflow in division in <関数> (line N)` | 終了ステータス 1 |
| リストのインデックス範囲外（`xs[i]`、`list_at`） | `rw: list_at: index out of bounds` | abort（SIGABRT） |
| 文字列のインデックス範囲外 | `rw: string index out of range` | abort |
| `Bytes` のインデックス範囲外 | `rw: Bytes index out of range` | abort |
| 辞書にキーがない（`d[k]`） | `rw: dict key not found: <キー>` | abort |
| 閉じたチャネルへの送信 | `rw: send on a closed channel` | abort |
| ロックされていない `Mutex` のアンロック | `rw: unlock of a mutex that is not locked` | abort |
| 読み取りロックなしの `rwlock_unlock_read` | `rw: read unlock of an RWLock that is not read-locked` | abort |
| 書き込みロックなしの `rwlock_unlock_write` | `rw: write unlock of an RWLock that is not write-locked` | abort |
| `rand_int(lo, hi)` で `lo > hi` | `rw: rand_int: lo is greater than hi` | abort |
| 空のリストへの `await_any` | `rw: await_any of an empty list` | abort |
| `chan_new` の容量が負 | `rw: chan_new: negative capacity` | abort |

- 整数除算のチェックは `--unchecked` で省けます。省いた場合の 0 除算は
  未定義動作です。`INT64_MIN % -1` はチェックの有無にかかわらず 0 です。
- `+`、`-`、`*` のオーバーフローはチェックされず、折り返します（検査付きの
  演算は [5.11](#511-オーバーフローを扱う演算)）。
- 浮動小数点の除算は IEEE 754 に従います（`inf`、`nan`）。
- `rwc run` は子プロセスの終了ステータスを返します。abort の場合は
  シグナルによる終了になります。

詳細: [spec 42](../specs/42-checked-division.md)

### 9.3 I/O エラー（last_error）

I/O 系の組み込み関数は失敗を -1 や空の `Bytes` で返し、原因を errno 形式で
ファイバーごとに保存します。`last_error()` は直前の I/O 系関数の結果
（成功なら 0）を返します。errno の番号は OS によって異なるので、
`error_name` の名前で比較します。

```rw
def main() -> int:
    c = dial("tcp://127.0.0.1:1")
    if c < 0:
        print(error_name(last_error()))    # 例: ECONNREFUSED
    fd = open("/no/such/file", "r")
    if fd < 0:
        print(error_message(last_error()))
    return 0
```

- `read` が空を返したとき、`last_error()` が 0 なら EOF、それ以外ならエラー
  です。
- 不正なアドレスや未対応の `open` モードは `EINVAL`、名前解決の失敗は
  rw 独自の `ENOHOST`（10001）です。
- `tls://` では `ECERT`（サーバーの証明書を受け入れられない）、`ETLS`（TLS の
  その他のエラー）、`ENOTLS`（OpenSSL 3 が見つからない）も返ります。理由は
  `error_message` で分かります。
- `last_error()` を更新するのは I/O、ネットワーク、ファイルシステム、
  プロセスの組み込み関数です。それ以外の関数は値を変えません。
- `SIGPIPE` は無視されるので、閉じた相手への書き込みはプロセスを殺さず
  `EPIPE` などのエラーになります。

詳細: [spec 51](../specs/51-io-errors.md)

### 9.4 テスト（rwc test と assert_eq）

```rw
# test_math.rw
def add(a: int, b: int) -> int:
    return a + b

def test_add() -> void:
    assert_eq(add(2, 3), 5)
```

- テストファイルは `test_*.rw` または `*_test.rw` という名前の普通の
  モジュールで、`main` を定義しません。テストに `pub` は要りません。
- テストは引数のないトップレベル関数 `test_*` です。戻り値は無視されます。
- 各テストは別プロセスで並列に実行され、正常に戻れば成功、`assert` や
  `assert_eq` の失敗、実行時チェック、`os_exit(n)`（n ≠ 0）、クラッシュ、
  タイムアウトで失敗です。
- `assert_eq` は文字列をエスケープ付きの引用形式で表示し、複数行なら最初に
  異なる行も示します。`float` は `==` で比較し、17 桁で表示します。複合型は
  `str()` と同じ形で表示し、長いときは最初に異なる箇所の前後も示します。

詳細: [spec 68](../specs/68-rwc-test.md)

---

## 10. 仕様書の索引

各機能の設計の経緯は次の仕様書にあります。spec 01–06 は初期の MVP の
記述で、現在の実装とは異なる点があります（型推論がない、`for` がない、
など）。

| 分野 | 仕様書 |
|---|---|
| 全体・MVP | [01](../specs/01-overview.md), [02](../specs/02-syntax-and-types.md), [03](../specs/03-runtime-and-irgen.md), [04](../specs/04-diagnostics-and-testing.md) |
| ファイバーとスケジューラ | [05](../specs/05-fibers.md), [06](../specs/06-scheduler-mn.md), [19](../specs/19-fiber-lifecycle.md), [23](../specs/23-preemption.md), [24](../specs/24-park-after-save.md) |
| 文字列と Bytes | [07](../specs/07-string-builtins.md), [08](../specs/08-bytes-type.md), [18](../specs/18-string-search.md), [28](../specs/28-string-builtins.md), [55](../specs/55-string-extras.md), [94](../specs/94-bytes-operations.md) |
| コレクション | [09](../specs/09-list-type.md), [22](../specs/22-generic-list.md), [29](../specs/29-list-syntax.md), [31](../specs/31-dict.md), [36](../specs/36-dict-literals.md), [37](../specs/37-tuples.md), [90](../specs/90-dict-keys.md), [102](../specs/102-list-comprehensions.md) |
| Option / Result / match | [10](../specs/10-option-type.md), [11](../specs/11-result-type.md), [30](../specs/30-generic-option-result.md), [38](../specs/38-value-match.md), [74](../specs/74-tuple-patterns.md), [75](../specs/75-match-exhaustiveness.md), [77](../specs/77-enums.md), [79](../specs/79-error-handling.md), [87](../specs/87-enum-payloads.md), [96](../specs/96-if-case-unwrap.md), [110](../specs/110-match-values.md) |
| 構文 | [13](../specs/13-for-range-loop.md), [14](../specs/14-ternary-expr.md), [27](../specs/27-compound-assignment.md), [32](../specs/32-local-inference.md), [34](../specs/34-fstrings.md), [35](../specs/35-constants.md), [41](../specs/41-default-keyword-args.md), [47](../specs/47-with-defer.md), [85](../specs/85-multi-line-brackets.md), [89](../specs/89-in-operator.md), [91](../specs/91-for-unpacking.md), [92](../specs/92-format-specs.md), [93](../specs/93-string-literals.md), [95](../specs/95-panic-never.md), [97](../specs/97-constant-expressions.md), [99](../specs/99-iterators.md), [101](../specs/101-small-syntax.md), [116](../specs/116-variadic-parameters.md) |
| レコード・関数値・クロージャ・ジェネリクス | [20](../specs/20-records.md), [21](../specs/21-function-values.md), [33](../specs/33-methods.md), [71](../specs/71-closures.md), [98](../specs/98-record-extras.md), [108](../specs/108-generic-functions.md), [109](../specs/109-traits.md), [115](../specs/115-generic-types.md) |
| 変換と演算 | [26](../specs/26-conversions.md), [42](../specs/42-checked-division.md), [80](../specs/80-sized-integers.md), [83](../specs/83-overflow-arithmetic.md), [88](../specs/88-structural-equality.md) |
| C との連携 | [81](../specs/81-extern-c.md), [129](../specs/129-pointer-memory.md), [130](../specs/130-export-c.md), [131](../specs/131-freestanding.md), [132](../specs/132-assembly.md), [133](../specs/133-kernel-threads.md) |
| モジュール | [17](../specs/17-namespaced-imports.md), [54](../specs/54-stdlib-bufio.md), [100](../specs/100-alias-imports.md), [105](../specs/105-project-manifest.md), [106](../specs/106-package-namespaces.md), [107](../specs/107-git-dependencies.md), [117](../specs/117-directory-modules.md) |
| 並行処理 | [39](../specs/39-sleep-and-clocks.md), [44](../specs/44-channels.md), [45](../specs/45-await-all-any.md), [46](../specs/46-mutex.md), [76](../specs/76-rwlock-condvar.md), [78](../specs/78-select.md), [82](../specs/82-cancel-timeout.md), [86](../specs/86-spawn-any-call.md), [103](../specs/103-select-send-timeout.md), [112](../specs/112-colorless-functions.md) |
| I/O とネットワーク | [12](../specs/12-netpoller-tcp.md), [15](../specs/15-file-io.md), [16](../specs/16-async-file-io.md), [25](../specs/25-blocking-fd-offload.md), [50](../specs/50-dial-listen-open.md), [51](../specs/51-io-errors.md), [52](../specs/52-write-all.md), [53](../specs/53-io-timeouts.md), [56](../specs/56-socket-options.md), [69](../specs/69-udp.md), [127](../specs/127-tls.md) |
| OS・プロセス・ファイルシステム | [40](../specs/40-os-api.md), [43](../specs/43-random.md), [57](../specs/57-signals-graceful-shutdown.md), [59](../specs/59-fs-path.md), [61](../specs/61-process.md) |
| 標準ライブラリ・Web | [58](../specs/58-json.md), [60](../specs/60-log.md), [62](../specs/62-url-web-requests.md), [63](../specs/63-web-static-middleware.md), [64](../specs/64-web-keepalive.md), [65](../specs/65-web-chunked-requests.md), [66](../specs/66-template.md), [111](../specs/111-text-and-utf8.md), [128](../specs/128-playground.md) |
| ツールとランタイム | [48](../specs/48-rwc-check.md), [49](../specs/49-did-you-mean.md), [67](../specs/67-garbage-collection.md), [113](../specs/113-values-and-sharing.md), [114](../specs/114-wasm-plan.md), [68](../specs/68-rwc-test.md), [70](../specs/70-optimization-levels.md), [84](../specs/84-multiple-errors.md), [104](../specs/104-rwc-fmt.md), [118](../specs/118-diagnostic-labels.md), [119](../specs/119-rwc-lint.md), [120](../specs/120-debug-information.md), [121](../specs/121-language-server.md), [122](../specs/122-tree-sitter.md), [123](../specs/123-vscode.md), [124](../specs/124-repl.md), [125](../specs/125-rwc-doc.md), [126](../specs/126-incremental-builds.md) |
