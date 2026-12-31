# 6. うまくいかないときの扱い

プログラム: [`06_errors.rw`](../../../examples/tutorial/06_errors.rw)

rw には例外も null もありません。結果がないかもしれない関数は、それを型で表します。
`Option[int]` は `Some(n)` か `None` のどちらかです。

```rw
def find(names: List[string], name: string) -> Option[int]:
    for i, n in enumerate(names):
        if n == name:
            return Some(i)
    return None
```

値を取り出すには両方の場合を書く必要があるので、忘れることがありません。

```rw
match find(names, "bob"):
    case Some(i):
        print(f"found at {i}")
    case None:
        print("not found")
```

片方の場合が主なら、`if case` で短く書けます。

```rw
if case Some(i) = find(names, "carol"):
    print(i)
else:
    print("no carol")
```

`Result[int, string]` は、値がない理由も表します。`Ok(n)` か `Err(理由)` です。

```rw
def parse_age(text: string) -> Result[int, string]:
    match str_to_int(text):
        case Some(n):
            if n < 0:
                return Err(f"{n} is negative")
            return Ok(n)
        case None:
            return Err(f"`{text}` is not a number")
```

呼び出しの後ろに `?` を付けると、`Ok` の中の値を取り出します。`Err` だったときは、
その `Err` を返してすぐに関数を終えます。

```rw
def total_age(a: string, b: string) -> Result[int, string]:
    return Ok(parse_age(a)? + parse_age(b)?)
```

プログラム全体の出力です。

```text
found at 1
no carol
total: 56
error: `x` is not a number
error: -1 is negative
```

---

前: [自分の型を作る](05-records.md) · 次: [同時に動かす](07-spawn.md)
