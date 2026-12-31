# 8. チャネル

プログラム: [`08_channels.rw`](../../../examples/tutorial/08_channels.rw)

動いている処理どうしは、チャネルで値を受け渡します。片方が送り、もう片方が受け取り
ます。次の関数は、チャネルが閉じて空になるまで数を受け取り続けます。

```rw
def square_worker(jobs: Channel[int], results: Channel[int]) -> int:
    done = 0
    for n in jobs:            # ends when jobs is closed and empty
        chan_send(results, n * n)
        done += 1
    return done
```

`chan_new(10)` は、値を 10 個までためられるチャネルを作ります。いっぱいのときは、
送る側が待ちます。3 つの処理で仕事を分け合います。

```rw
jobs: Channel[int] = chan_new(10)
results: Channel[int] = chan_new(10)
workers = [spawn square_worker(jobs, results) for i in range(3)]
```

```rw
for n in range(1, 6):
    chan_send(jobs, n)
chan_close(jobs)
done = 0
for d in await_all(workers):
    done += d
print(f"{done} jobs done")
chan_close(results)
```

もう送らないと決まったら閉じます。すると、そのチャネルを読むループが終わります。
どの処理も、こなした仕事の数を返します。

`select` は複数のものを同時に待ち、最初に準備ができたものを選びます。ここでは、値が
届くか 50 ミリ秒たつかのどちらかです。

```rw
slow: Channel[string] = chan_new(0)
select:
    case chan_recv(slow) as v:
        print("got a value")
    case timeout(50):
        print("nothing came")
```

プログラム全体の出力です。

```text
5 jobs done
55
nothing came
```

---

前: [同時に動かす](07-spawn.md) · 次: [複数のファイルとテスト](09-modules.md)
