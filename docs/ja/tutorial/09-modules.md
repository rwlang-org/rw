# 9. 複数のファイルとテスト

プログラム: [`09_modules.rw`](../../../examples/tutorial/09_modules.rw), [`temperature.rw`](../../../examples/tutorial/temperature.rw), [`test_temperature.rw`](../../../examples/tutorial/test_temperature.rw)

ファイル 1 つがモジュール 1 つです。次は `temperature.rw` です。

```rw
# Conversions between Celsius and Fahrenheit.
def to_fahrenheit(c: float) -> float:
    return c * 9.0 / 5.0 + 32.0

def to_celsius(f: float) -> float:
    return (f - 32.0) * 5.0 / 9.0
```

同じディレクトリのほかのファイルから、名前で読み込めます。

```rw
import temperature
from temperature import to_celsius

def main() -> int:
    print(temperature.to_fahrenheit(100.0))
    print(to_celsius(32.0))
    return 0
```

```text
212
0
```

[標準ライブラリ](../stdlib.md)も同じ方法で、`import json` のように使えます。

テストは、名前が `test_` で始まるファイルに書いた、名前が `test_` で始まる関数です。
次は `test_temperature.rw` です。

```rw
import temperature

def test_boiling() -> void:
    assert_eq(temperature.to_fahrenheit(100.0), 212.0)

def test_there_and_back() -> void:
    assert_eq(temperature.to_celsius(temperature.to_fahrenheit(20.0)), 20.0)
```

ディレクトリ内のすべてのテストを動かします。

```sh
rwc test .
```

ここから先は、次のものが役に立ちます。

- [言語リファレンス](../language.md)に、すべてが詳しく書いてあります。
- [`examples/`](../../../examples/) に、機能ごとの小さなプログラムがあります。
- `rwc fmt` でファイルを整形し、`rwc watch` で変更のたびに動かし直せます。
- git リポジトリのライブラリを使うには、
  [言語リファレンス](../language.md#12-コンパイルと実行)の `rwc add` を見てください。

---

前: [チャネル](08-channels.md)
