"""stdlib/utf8.rw against Python's UTF-8 decoder (spec 111)."""

from __future__ import annotations

import itertools
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# For each line of hexadecimal digits on standard input: whether the bytes are
# valid, then the code points, then whether the characters join to the input.
PROGRAM = """
import bufio
import utf8

def unhex(line: string) -> string:
    out: List[u8] = [u8(byte_value(line, i)) for i in range(0, len(line), 2)]
    return str_from_bytes(bytes_from_list(out))

def digit(c: int) -> int:
    return c - 48 if c < 58 else c - 87

def byte_value(line: string, i: int) -> int:
    return digit(byte_at(line, i)) * 16 + digit(byte_at(line, i + 1))

def main() -> int:
    r = bufio.reader(0)
    while true:
        match r.read_line():
            case Some(line):
                s = unhex(line)
                cps = utf8.codepoints(s)
                whole = str_join(utf8.chars(s), "") == s and utf8.count(s) == len(cps)
                print(f"{utf8.valid(s)} {cps} {whole}")
            case None:
                break
    return 0
"""


def _codepoints(data: bytes) -> list[int]:
    """What utf8.codepoints gives: U+FFFD for each byte that is not valid."""
    out, i = [], 0
    while i < len(data):
        for size in range(1, 5):
            try:
                out.append(ord(data[i : i + size].decode("utf-8")))
                i += size
                break
            except (UnicodeDecodeError, TypeError):
                continue
        else:
            out.append(0xFFFD)
            i += 1
    return out


def _is_valid(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def test_agrees_with_python(tmp_path: Path):
    # The bytes at which the rules of UTF-8 change, in all combinations.
    edges = [0x00, 0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC1, 0xC2, 0xDF]
    leads = [0xE0, 0xE1, 0xED, 0xEF, 0xF0, 0xF1, 0xF4, 0xF5, 0xFF]
    cases = [bytes(c) for n in (1, 2) for c in itertools.product(edges + leads, repeat=n)]
    tails = [0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC2]
    cases += [bytes((a, *t)) for a in leads for t in itertools.product(tails, repeat=2)]
    cases += [bytes((a, *t)) for a in leads for t in itertools.product(tails, repeat=3)]
    cases += [chr(cp).encode() for cp in (0x7FF, 0x800, 0xD7FF, 0xE000, 0xFFFD, 0xFFFF, 0x10000, 0x10FFFF)]
    cases += ["aé日😀 e\u0301".encode(), b"", b"ok\xe6\x97"]

    src = tmp_path / "prog.rw"
    src.write_text(PROGRAM)
    exe = tmp_path / "prog"
    subprocess.run([sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(exe)], check=True, cwd=REPO)
    stdin = "".join(c.hex() + "\n" for c in cases)
    r = subprocess.run([str(exe)], input=stdin, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr

    lines = r.stdout.splitlines()
    assert len(lines) == len(cases)
    for data, line in zip(cases, lines, strict=True):
        want = f"{str(_is_valid(data)).lower()} {_codepoints(data)} true"
        assert line == want, data.hex()


def test_decode_outside_the_string(tmp_path: Path):
    src = tmp_path / "prog.rw"
    src.write_text(
        "import utf8\n"
        "def main() -> int:\n"
        '    print([utf8.decode("a", 1), utf8.decode("a", -1), utf8.decode("", 0)])\n'
        "    return 0\n"
    )
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "run", str(src)], capture_output=True, text=True, cwd=REPO)
    assert r.stdout == "[(65533, 0), (65533, 0), (65533, 0)]\n", r.stderr


def test_long_text_is_linear(tmp_path: Path):
    # Copying the list for each character would take minutes here.
    src = tmp_path / "prog.rw"
    src.write_text(
        "import utf8\n"
        "def main() -> int:\n"
        '    s = str_join(["日" for _i in range(400000)], "")\n'
        "    print([len(utf8.chars(s)), len(utf8.codepoints(s))])\n"
        "    return 0\n"
    )
    r = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "run", str(src)], capture_output=True, text=True, timeout=60, cwd=REPO
    )
    assert r.stdout == "[400000, 400000]\n", r.stderr
