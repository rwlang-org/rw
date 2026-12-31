# 3. 関数・条件分岐・ループ

プログラム: [`03_functions.rw`](../../../examples/tutorial/03_functions.rw)

関数の引数と戻り値には、必ず型を書きます。

```rw
def area(width: int, height: int) -> int:
    return width * height
```

結果を返さない関数の型は `void` です。引数には既定値を付けられ、呼び出すときに
引数の名前を書けます。

```rw
def greet(name: string, greeting: string = "hello") -> void:
    print(f"{greeting}, {name}")
```

```rw
greet("Ann")
greet("Bob", greeting="good morning")
```

条件分岐は `if`、`elif`、`else` です。条件には `bool` を書きます。

```rw
def grade(score: int) -> string:
    if score >= 80:
        return "good"
    elif score >= 60:
        return "ok"
    else:
        return "try again"
```

`while` は、条件が真の間くり返します。

```rw
def countdown(n: int) -> void:
    while n > 0:
        print(n)
        n -= 1
    print("go")
```

`for` と `range(1, 11)` で 1 から 10 まで数えます。`continue` は次の回へ進み、
`break` はループを終えます。

```rw
total = 0
for i in range(1, 11):
    if i % 2 == 1:
        continue
    total += i
print(total)
```

プログラム全体の出力です。

```text
12
hello, Ann
good morning, Bob
ok
3
2
1
go
30
```

---

前: [変数と型](02-variables.md) · 次: [リスト・辞書・文字列](04-collections.md)
