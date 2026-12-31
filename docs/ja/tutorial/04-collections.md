# 4. リスト・辞書・文字列

プログラム: [`04_collections.rw`](../../../examples/tutorial/04_collections.rw)

リストは、同じ型の値を順に並べたものです。先頭の番号は 0 です。

```rw
scores = [70, 85, 92]
print(scores[0])
print(len(scores))
for s in scores:
    print(s)
```

リストの中身は変わりません。`scores[0] = 1` とは書けません。そのため、第 7 課の
ように同時に動く処理の間でも安全に共有できます。代わりに、`list_push` や内包表記で
新しいリストを作ります。

```rw
# A list never changes. list_push gives a new one.
more = list_push(scores, 60)
passed = [s for s in more if s >= 70]
print(passed)
```

辞書は、キーから値を引きます。こちらは変更できます。

```rw
ages = {"ann": 31, "bob": 25}
ages["carol"] = 40
if "bob" in ages:
    print(ages["bob"])
for name, age in dict_items(ages):
    print(f"{name} is {age}")
```

存在しないキーを読むとプログラムが止まります。先に `in` で確かめるか、`dict_get`
を使います（第 6 課を読むと使い方が分かります）。

文字列の関数は `str_` で始まります。

```rw
line = "red,green,blue"
for color in str_split(line, ","):
    print(str_upper(color))
```

プログラム全体の出力です。

```text
70
3
70
85
92
[70, 85, 92]
25
ann is 31
bob is 25
carol is 40
RED
GREEN
BLUE
```

---

前: [関数・条件分岐・ループ](03-functions.md) · 次: [自分の型を作る](05-records.md)
