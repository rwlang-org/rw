# コマンドラインのプログラム

プログラム: [`word_count.rw`](../../../examples/cookbook/word_count.rw)

小さな `wc` です。ファイルか標準入力の単語を数え、`-l` を付けると行を数えます。

まず、引数を自分の型の値に変換します。引数の誤りは `Err` にします。残りの部分は、もう
引数そのものを見ません。

```rw
class Options:
    lines: bool
    files: List[string]

def parse_args(args: List[string]) -> Result[Options, string]:
    lines = false
    files: List[string] = []
    for a in args:
        if a == "-l":
            lines = true
        elif a != "-" and str_starts_with(a, "-"):
            return Err(f"unknown option {a}")
        else:
            files = list_push(files, a)
    return Ok(Options(lines, files if len(files) > 0 else ["-"]))
```

ファイルの読み込みは失敗することがあり、それを `Option` で表します。`-` は標準入力です。

```rw
def read_input(file: string) -> Option[string]:
    if file == "-":
        return Some(process.read_all(0))
    return fs.read_file(file)
```

`main` の戻り値が終了ステータスです。慣例では、引数の誤りは 2、失敗は 1 です。読めない
ファイルがあっても、残りの処理を続けます。

```rw
# Errors go to standard error (2), so they do not mix with the result.
def warn(message: string) -> void:
    write_all(2, bytes_from_str(message + "\n"))

def main() -> int:
    match parse_args(os_args()[1:]):
        case Err(message):
            warn(f"word_count: {message}")
            warn("usage: word_count [-l] [FILE...]")
            return 2
        case Ok(options):
            status = 0
            for file in options.files:
                match read_input(file):
                    case Some(text):
                        print(f"{count(text, options.lines):>7} {file}")
                    case None:
                        warn(f"word_count: cannot read {file}")
                        status = 1
            return status
```

`rwc run` は引数を渡せないので、ビルドして使います。

```sh
rwc build word_count.rw
./word_count -l README.md
echo 'two words' | ./word_count
```
