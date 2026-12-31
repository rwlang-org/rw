# 7. 同時に動かす

プログラム: [`07_spawn.rw`](../../../examples/tutorial/07_spawn.rw)

ネットワークからの読み込みのように、少し時間のかかる関数です。

```rw
def fetch(name: string, ms: int) -> string:
    sleep(ms)                 # stands for a slow network request
    return f"data of {name}"
```

`spawn` は呼び出しを始め、終わるのを待たずに先へ進みます。結果は `Future[string]`、
つまり「あとで手に入る `string`」です。`await` でそれを待ちます。

```rw
a = spawn fetch("a", 200)
b = spawn fetch("b", 200)
print("both are running")
print(await a)
print(await b)
```

2 つの呼び出しは同時に待つので、400 ミリ秒ではなく 200 ミリ秒で終わります。動いて
いるのは OS のスレッドではなくファイバです。軽いので、10 万個でも動かせます。

たくさん動かすときは、リストにしてまとめて待ちます。

```rw
tasks = [spawn fetch(f"page {i}", 200) for i in range(1, 4)]
for page in await_all(tasks):
    print(page)
```

結果は、終わった順ではなくリストの順に並びます。

最後に時間を測っています。1 つずつ順に動かすと、5 件で 1000 ミリ秒かかるところです。

```rw
elapsed = time_ms() - start
print(elapsed < 800)      # five requests of 200 ms each
```

プログラム全体の出力です。

```text
both are running
data of a
data of b
data of page 1
data of page 2
data of page 3
true
```

---

前: [うまくいかないときの扱い](06-errors.md) · 次: [チャネル](08-channels.md)
