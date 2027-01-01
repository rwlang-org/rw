"""extern "c" with a user C library: rwc run -L DIR -l LIB (spec 81)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

C_SRC = """
#include <stdint.h>
int32_t mix(int32_t a, uint8_t b, int8_t c) { return a * 1000 + b * 10 + c; }
uint8_t low_byte(uint32_t x) { return (uint8_t)x; }
double scale(double x, int64_t k) { return x * (double)k; }
"""

RW_SRC = """
extern "c" def mix(a: i32, b: u8, c: i8) -> i32
extern "c" def low_byte(x: u32) -> u8
extern "c" def scale(x: float, k: int) -> float

def main() -> int:
    print(mix(7, 250, -3))
    print(low_byte(0x12345678))
    print(scale(1.5, 4))
    return 0
"""


@pytest.mark.skipif(shutil.which("clang") is None and shutil.which("cc") is None, reason="needs a C compiler")
def test_link_a_user_library(tmp_path):
    cc = shutil.which("clang") or shutil.which("cc")
    (tmp_path / "mylib.c").write_text(C_SRC)
    subprocess.run([cc, "-c", "-fPIC", "-o", str(tmp_path / "mylib.o"), str(tmp_path / "mylib.c")], check=True)
    subprocess.run(["ar", "rcs", str(tmp_path / "libmylib.a"), str(tmp_path / "mylib.o")], check=True)
    src = tmp_path / "p.rw"
    src.write_text(RW_SRC)
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "run", str(src), "-L", str(tmp_path), "-l", "mylib"],
                       capture_output=True, text=True, cwd=REPO, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["9497", "120", "6"]
    # `rwc test` links the library too.
    (tmp_path / "test_p.rw").write_text(
        'extern "c" def low_byte(x: u32) -> u8\n\n'
        "def test_low() -> void:\n    assert_eq(low_byte(0x12345678), 120)\n")
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "test", str(tmp_path / "test_p.rw"),
                        "-L", str(tmp_path), "-l", "mylib"],
                       capture_output=True, text=True, cwd=REPO, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_library_is_a_linker_error(tmp_path):
    src = tmp_path / "p.rw"
    src.write_text('extern "c" def nope_rw_test() -> int\n\ndef main() -> int:\n    print(nope_rw_test())\n    return 0\n')
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(tmp_path / "p")],
                       capture_output=True, text=True, cwd=REPO, timeout=120)
    assert r.returncode != 0
    assert "linker error" in r.stderr and "nope_rw_test" in r.stderr


CALLER = """
#include <stdbool.h>
#include <stdint.h>
int8_t  rwt_add8(int8_t a, int8_t b);
uint16_t rwt_low(uint32_t x);
bool    rwt_even(int64_t n);
double  rwt_half(double x);
void    rwt_visit(const char *name, int32_t *total);

int64_t call_them(int64_t n) {
    /* Without the promotion of results, these would see stray upper bits. */
    int64_t sum = rwt_add8(100, 100);           /* wraps to -56 */
    sum = sum * 100000 + rwt_low(0x12345678);   /* 0x5678 = 22136 */
    if (rwt_even(n)) sum += 1;
    if (rwt_even(n + 1)) sum += 1000000000;
    sum += (int64_t)rwt_half(5.0);              /* 2 */
    int32_t total = 0;
    for (int i = 0; i < 3; i++) rwt_visit("abc", &total);
    return sum * 100 + total;                   /* 9 */
}
"""

EXPORTS = """
extern "c" def rwt_add8(a: i8, b: i8) -> i8:
    return a + b

extern "c" def low(x: u32) -> u16 as "rwt_low":
    return u16(x)

extern "c" def rwt_even(n: int) -> bool:
    return n % 2 == 0

pub extern "c" def rwt_half(x: float) -> float:
    return x / 2.0
"""

EXPORTS_MAIN = """
import lib

extern "c" def rwt_visit(name: ptr[u8], total: ptr[i32]) -> void:
    xs = [b for b in bytes_from_str(str_from_cstr(name))]
    sleep(1)          # gives way to other fibers, in the middle of a C function
    ptr_store(total, ptr_load(total) + i32(len(xs)))

extern "c" def call_them(n: int) -> int

def work() -> int:
    return call_them(4)

def main() -> int:
    print(call_them(4))
    print(await_all([spawn work() for _ in range(20)]) == [call_them(4) for _ in range(20)])
    print(lib.rwt_half(3.0))
    return 0
"""


@pytest.mark.parametrize("options", [[], ["-O0"], ["--incremental"]])
@pytest.mark.skipif(shutil.which("clang") is None and shutil.which("cc") is None, reason="needs a C compiler")
def test_c_calls_rw(tmp_path, monkeypatch, options):
    """extern "c" functions with a body (spec 130)."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    cc = shutil.which("clang") or shutil.which("cc")
    (tmp_path / "caller.c").write_text(CALLER)
    subprocess.run([cc, "-O2", "-c", "-fPIC", "-o", "caller.o", "caller.c"], check=True, cwd=tmp_path)
    subprocess.run(["ar", "rcs", "libcaller.a", "caller.o"], check=True, cwd=tmp_path)
    (tmp_path / "lib.rw").write_text(EXPORTS)
    (tmp_path / "p.rw").write_text(EXPORTS_MAIN)
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "run", *options, str(tmp_path / "p.rw"),
                        "-L", str(tmp_path), "-l", "caller"], capture_output=True, text=True, cwd=REPO, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [str((-56 * 100000 + 22136 + 1 + 2) * 100 + 9), "true", "1.5"]
