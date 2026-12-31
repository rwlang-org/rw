# 9. Several files, and tests

Program: [`09_modules.rw`](../../examples/tutorial/09_modules.rw), [`temperature.rw`](../../examples/tutorial/temperature.rw), [`test_temperature.rw`](../../examples/tutorial/test_temperature.rw)

Each file is a module. This one is `temperature.rw`:

```rw
# Conversions between Celsius and Fahrenheit.
def to_fahrenheit(c: float) -> float:
    return c * 9.0 / 5.0 + 32.0

def to_celsius(f: float) -> float:
    return (f - 32.0) * 5.0 / 9.0
```

Another file in the same directory imports it by its name:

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

The [standard library](../stdlib.md) works the same way: `import json`.

Tests are functions with a name that starts with `test_`, in a file whose name
does too. This is `test_temperature.rw`:

```rw
import temperature

def test_boiling() -> void:
    assert_eq(temperature.to_fahrenheit(100.0), 212.0)

def test_there_and_back() -> void:
    assert_eq(temperature.to_celsius(temperature.to_fahrenheit(20.0)), 20.0)
```

Run all tests of the directory:

```sh
rwc test .
```

Where to go from here:

- The [language reference](../language.md) describes everything in detail.
- [`examples/`](../../examples/) has a small program for each feature.
- `rwc fmt` formats your files, `rwc watch` reruns a program when you change it.
- To use a library from a git repository, see `rwc add` in the
  [language reference](../language.md#12-compiling-and-running).

---

Previous: [Channels](08-channels.md)
