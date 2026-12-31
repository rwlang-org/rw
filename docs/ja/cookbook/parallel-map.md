# 並列 map

プログラム: [`parallel_map.rw`](../../../examples/cookbook/parallel_map.rw)

要素ごとに処理を始め、全部を待ちます。結果は入力と同じ順に並びます。

```rw
def fetch_all(urls: List[string]) -> List[string]:
    return await_all([spawn fetch(u) for u in urls])
```

相手によっては、一度に千件も送ると困ります。`limit` 個までためられるチャネルを入口に
します。始める前に値を 1 つ入れ、終わったら 1 つ取り出します。`defer` を使うと、
どこで関数を抜けても取り出しが行われます。

```rw
def fetch_in_slot(url: string, slots: Channel[bool]) -> string:
    chan_send(slots, true)    # waits while all places are taken
    defer chan_recv(slots)
    return fetch(url)

def fetch_limited(urls: List[string], limit: int) -> List[string]:
    slots: Channel[bool] = chan_new(limit)
    return await_all([spawn fetch_in_slot(u, slots) for u in urls])
```

両方を動かし、かかった時間も確かめます。

```rw
urls = [f"/page/{i}" for i in range(1, 7)]

start = time_ms()
for page in fetch_all(urls):
    print(len(page))
print(time_ms() - start < 200)     # 6 x 50 ms would be 300

start = time_ms()
pages = fetch_limited(urls, 2)
print(pages[5])
print(time_ms() - start >= 150)    # three rounds of two
```

```text
20
20
20
20
20
20
true
<html>/page/6</html>
true
```

計算だけの処理では、プロセッサの数より多く動かしても速くなりません。
[言語リファレンス](../language.md#13-環境変数)の `RW_WORKERS` を見てください。
