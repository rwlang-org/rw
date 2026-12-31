# 1. 最初のプログラム

プログラム: [`01_hello.rw`](../../../examples/tutorial/01_hello.rw)

[INSTALL.md](../../../INSTALL.md) のとおりに rw をインストールし、次の内容を
`hello.rw` という名前で保存します。

```rw
# My first rw program.
def main() -> int:
    print("hello, rw")
    return 0
```

実行します。

```sh
rwc run hello.rw
```

```text
hello, rw
```

- プログラムは `main` から始まります。`main` は `int` を返し、それがプログラムの
  終了ステータスになります。0 は成功です。
- 関数の中身は、Python と同じく字下げします。空白 4 つが普通です。
- `#` から行末まではコメントです。
- `print` は値を 1 つ書いて改行します。

`rwc run` はコンパイルしてそのまま実行します。`rwc build hello.rw` とすると、
`rwc` なしで動く実行ファイル `hello` ができます。

---

次: [変数と型](02-variables.md)
