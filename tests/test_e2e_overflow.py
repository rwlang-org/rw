"""checked_* and saturating_* arithmetic (spec 83)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

# Every pair of 8-bit operands, compared with the same operation on int.
PROGRAM = """
MIN64: int = -9223372036854775808

def check_i8(op: string, x: i8, y: i8, c: Option[i8], s: i8, exact: int) -> int:
    fits = exact >= -128 and exact <= 127
    clamped = -128 if exact < -128 else (127 if exact > 127 else exact)
    ok = int(s) == clamped
    match c:
        case Some(v):
            ok = ok and fits and int(v) == exact
        case None:
            ok = ok and not fits
    if not ok:
        print(f"i8 {x} {op} {y}")
        return 1
    return 0

def all_i8() -> int:
    bad = 0
    for i in range(-128, 128):
        for j in range(-128, 128):
            x = i8(i)
            y = i8(j)
            bad += check_i8("+", x, y, checked_add(x, y), saturating_add(x, y), i + j)
            bad += check_i8("-", x, y, checked_sub(x, y), saturating_sub(x, y), i - j)
            bad += check_i8("*", x, y, checked_mul(x, y), saturating_mul(x, y), i * j)
    return bad

def check_u8(op: string, x: u8, y: u8, c: Option[u8], s: u8, exact: int) -> int:
    fits = exact >= 0 and exact <= 255
    clamped = 0 if exact < 0 else (255 if exact > 255 else exact)
    ok = int(s) == clamped
    match c:
        case Some(v):
            ok = ok and fits and int(v) == exact
        case None:
            ok = ok and not fits
    if not ok:
        print(f"u8 {x} {op} {y}")
        return 1
    return 0

def all_u8() -> int:
    bad = 0
    for i in range(0, 256):
        for j in range(0, 256):
            x = u8(i)
            y = u8(j)
            bad += check_u8("+", x, y, checked_add(x, y), saturating_add(x, y), i + j)
            bad += check_u8("-", x, y, checked_sub(x, y), saturating_sub(x, y), i - j)
            bad += check_u8("*", x, y, checked_mul(x, y), saturating_mul(x, y), i * j)
    return bad

def main() -> int:
    print(all_i8() + all_u8())
    # 64-bit limits, where there is no wider type to compare with.
    print(saturating_mul(MIN64, -1))
    print(saturating_sub(0, MIN64))
    print(saturating_add(MIN64, -1))
    top: u64 = 18446744073709551615
    print(saturating_mul(top, 2))
    print(is_none_u64(checked_add(top, 1)))
    return 0

def is_none_u64(o: Option[u64]) -> bool:
    match o:
        case Some(v):
            return v != v
        case None:
            return true
"""


@pytest.mark.parametrize("opt", ["0", "2"])
def test_matches_exact_arithmetic(tmp_path, opt):
    rw = tmp_path / "p.rw"
    rw.write_text(PROGRAM)
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "run", "-O", opt, str(rw)],
                       capture_output=True, text=True, cwd=REPO, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "0", "9223372036854775807", "9223372036854775807", "-9223372036854775808",
        "18446744073709551615", "true",
    ]
