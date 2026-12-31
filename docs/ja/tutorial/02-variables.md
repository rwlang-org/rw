# 2. 変数と型

プログラム: [`02_variables.rw`](../../../examples/tutorial/02_variables.rw)

変数は、最初に値を入れたときにできます。

```rw
# The type of a variable comes from its first value.
apples = 3
price = 1.5
name = "Ann"
open = true
```

基本の型は 4 つです。整数の `int`、小数を含む `float`、文字列の `string`、
`true` と `false` の `bool` です。型を書くこともできます。

```rw
# You can also write it.
count: int = 10
```

あとから別の値を入れられますが、同じ型の値だけです。`apples = "three"` は
エラーで、`rwc` がプログラムを動かす前に知らせます。

```rw
apples = apples + 2
count -= 1
```

`int` が自動で `float` になることはありません。`float(...)` で変換します。
逆は `int(...)` です。

```rw
# int and float do not mix by themselves.
total = float(apples) * price
print(f"{name} pays {total:.2f}")
```

`f"` で始まる文字列には、`{}` の中に式を書けます。`:` の後ろは表示のしかたで、
`.2f` は小数点以下 2 桁という意味です。

`int` どうしの割り算の結果は `int` です。

```rw
# / on ints drops the fraction; % is the remainder.
print(7 / 2)
print(7 % 2)
```

プログラム全体の出力です。

```text
5
9
Ann pays 7.50
3
1
the shop is open
```

---

前: [最初のプログラム](01-hello.md) · 次: [関数・条件分岐・ループ](03-functions.md)
