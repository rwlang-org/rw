# 5. 自分の型を作る

プログラム: [`05_records.rw`](../../../examples/tutorial/05_records.rw)

`class` は、いくつかの値と、それを扱う関数をまとめます。

```rw
class Account:
    owner: string
    balance: int = 0

    def deposit(self, amount: int) -> void:
        self.balance += amount

    def describe(self) -> string:
        return f"{self.owner}: {self.balance}"
```

クラスを呼び出すと値ができます。`balance` には既定値があるので省略できます。

```rw
a = Account(owner="Ann")
a.deposit(100)
print(a.describe())
```

数値と違い、代入してもコピーされず、同じものを指します。

```rw
# b is the same account, not a copy.
b = a
b.deposit(50)
print(a.balance)
```

`enum` は、いくつかの種類のうちのどれか 1 つになる型です。種類ごとに値を持てます。

```rw
enum Shape:
    Circle(float)
    Rect(float, float)
    Empty
```

`match` で種類ごとに分け、持っている値に名前を付けます。種類を書き忘れると
`rwc` が知らせます。

```rw
def area(s: Shape) -> float:
    match s:
        case Shape.Circle(r):
            return 3.14 * r * r
        case Shape.Rect(w, h):
            return w * h
        case Shape.Empty:
            return 0.0
```

プログラム全体の出力です。

```text
Ann: 100
150
3.14
6.00
0.00
```

---

前: [リスト・辞書・文字列](04-collections.md) · 次: [うまくいかないときの扱い](06-errors.md)
