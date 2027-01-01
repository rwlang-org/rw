"""`extern "asm"`: functions made of instructions (spec 132)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rwc.assembly import host_arch
from rwc.diagnostics import CompileError
from rwc.driver import compile_freestanding, compile_source

REPO = Path(__file__).resolve().parent.parent
ARM, X86 = "aarch64-unknown-none", "x86_64-unknown-none"

# The same functions for each processor.
FUNCTIONS = {"aarch64": '''
extern "asm" def add(a: int, b: int) -> int:
    "add {result}, {a}, {b}"

extern "asm" def add32(a: u32, b: u32) -> u32:
    "add {result}, {a}, {b}"

extern "asm" def same8(a: i8) -> i8:
    "mov {result}, {a}"

extern "asm" def wide(a: i8) -> int:
    "mov {result}, {a:x3}"

extern "asm" def sum_to(n: int) -> int:
    """
        mov {result}, #0
        mov {:x9}, {n}
    1:  add {result}, {result}, {:x9}
        subs {:x9}, {:x9}, #1
        b.ne 1b
    """

extern "asm" def is_zero(n: int) -> bool:
    "cmp {n}, #0"
    "cset {result}, eq"

extern "asm" def opposite(b: bool) -> bool:
    "eor {result}, {b}, #1"

extern "asm" def load(p: ptr[u64]) -> u64:
    "ldr {result}, [{p}]"

extern "asm" def store(p: ptr[u64], v: u64) -> void:
    "str {v}, [{p}]"

extern "asm" def same_pointer(p: ptr[u64]) -> ptr[u64]:
    "mov {result}, {p}"

extern "asm" def fixed(a: int, b: int) -> int:
    "sub x0, x0, x1     // {a:x0} {b:x1} {result:x0}"
    "mov {:x1}, #1"
''', "x86_64": '''
extern "asm" def add(a: int, b: int) -> int:
    "lea ({a}, {b}), {result}"

extern "asm" def add32(a: u32, b: u32) -> u32:
    "mov {a}, {result}"
    "add {b}, {result}"

extern "asm" def same8(a: i8) -> i8:
    "mov {a}, {result}"

extern "asm" def wide(a: i8) -> int:
    "movsx {a:cl}, {result}"

extern "asm" def sum_to(n: int) -> int:
    """
        xor {result}, {result}
        mov {n}, {:rcx}
    1:  add {:rcx}, {result}
        dec {:rcx}
        jnz 1b
    """

extern "asm" def is_zero(n: int) -> bool:
    "test {n}, {n}"
    "sete {result}"

extern "asm" def opposite(b: bool) -> bool:
    "mov {b}, {result}"
    "xor $1, {result}"

extern "asm" def load(p: ptr[u64]) -> u64:
    "mov ({p}), {result}"

extern "asm" def store(p: ptr[u64], v: u64) -> void:
    "mov {v}, ({p})"

extern "asm" def same_pointer(p: ptr[u64]) -> ptr[u64]:
    "mov {p}, {result}"

extern "asm" def fixed(a: int, b: int) -> int:
    "sub %rdx, %rax     # {a:rax} {b:rdx} {result:rax}"
    "mov $1, {:rdx}"
'''}

MAIN = '''
def apply(f: Callable[[int, int], int], a: int, b: int) -> int:
    return f(a, b)

def main() -> int:
    print(add(40, 2))
    print(add32(4294967295, 2))
    print(same8(-5))
    print(wide(-5))
    print(sum_to(10) + sum_to(3))
    print(is_zero(0))
    print(is_zero(4294967296))
    print(opposite(true))
    p = ptr_new(u64(7))
    store(p, load(p) * 3)
    print(ptr_load(same_pointer(p)))
    b = 7
    print(fixed(100, b) + b)
    print(fixed(b, b))
    print(apply(add, 1, 2))
    return 0
'''
EXPECTED = ["42", "1", "-5", "-5", "61", "true", "false", "false", "21", "100", "0", "3"]


@pytest.mark.parametrize("options", [{}, {"opt_level": 0}, {"debug": True}, {"incremental": True}])
def test_values_go_through_registers(tmp_path, options, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("RW_CACHE_DIR", str(tmp_path / "cache"))
    source, out = tmp_path / "t.rw", tmp_path / "t"
    source.write_text(FUNCTIONS[host_arch()] + MAIN)
    compile_source(source.read_text(), str(source), output=out, **options)
    r = subprocess.run([out], capture_output=True, text=True, check=True, timeout=60)
    assert r.stdout.splitlines() == EXPECTED


@pytest.mark.parametrize("target", [ARM, X86])
@pytest.mark.parametrize("level", [0, 2])
def test_both_processors(tmp_path, target, level):
    source = FUNCTIONS[target.split("-")[0]] + '''
extern "c" def start(a: int, p: ptr[u64]) -> int:
    store(p, load(same_pointer(p)) + u64(add32(u32(a), 3)))
    if is_zero(a) and opposite(is_zero(a + 1)):
        return wide(same8(i8(a)))
    return add(a, sum_to(a)) + fixed(a, 2)
'''
    compile_freestanding(source, "t.rw", tmp_path / "t.o", target=target, opt_level=level)


def _error(tmp_path: Path, source: str, target: str = ARM) -> tuple[str, int, int]:
    with pytest.raises(CompileError) as e:
        compile_freestanding(source, "t.rw", tmp_path / "t.o", target=target)
    d = e.value.diagnostics[0]
    assert d.file == "t.rw"
    return d.message, d.line, d.col


@pytest.mark.parametrize("signature, text, message", [
    ("(a: int) -> void", "nop", "the instructions do not use `{a}`"),
    ("() -> int", "nop", "no instruction gives the `{result}`"),
    ("() -> void", "mov {result}, #1", "`f` has no result"),
    ("() -> void", "mov {x}, #1", "`x` is not a parameter of `f`"),
    ("() -> void", "mov {}, #1", "expected the name of a parameter, or `result`, in `{}`"),
    ("() -> void", "ld1 {v0.4s}, [x0]", "`{` has no partner; write `{{` for a brace in an instruction"),
    ("(a: int) -> void", "mov {a:x0}, {a:x1}", "`a` cannot be in both `x0` and `x1`"),
    ("(result: int) -> void", "mov x0, {result}", "a parameter of an assembly function cannot be named `result`"),
    ("(a: float) -> void", "fmov d0, {a}", "parameter `a` of assembly function `f` cannot be `float`: only integers, "
     "bool, and ptr[T] can be in a register"),
    ("() -> string", "mov {result}, #0", "the return type of assembly function `f` cannot be `string`: only "
     "integers, bool, and ptr[T] can be in a register"),
])
def test_mistakes_in_the_declaration(tmp_path, signature, text, message):
    assert _error(tmp_path, f'extern "asm" def f{signature}:\n    "{text}"\n')[0] == message


NOT_STRINGS = 'the body of an extern "asm" function is strings with instructions'


@pytest.mark.parametrize("declaration, message", [
    ('extern "asm" def f() -> void', "expected ':' and instructions"),
    ('extern "asm" def f() -> void:\n    pass', NOT_STRINGS),
    ('extern "asm" def f() -> void:\n    f"{1}"', NOT_STRINGS),
    ('extern "asm" def f() -> void:\n    "nop"\n    return',
     NOT_STRINGS),
    ('extern "rust" def f() -> void', 'unsupported ABI "rust"; only extern "c" and extern "asm" are supported'),
])
def test_syntax_errors(tmp_path, declaration, message):
    assert message in _error(tmp_path, declaration + "\n")[0]


def test_mistakes_that_the_assembler_finds(tmp_path):
    good = 'extern "asm" def good() -> void:\n    "nop"\n\n'
    bad = good + 'extern "asm" def bad() -> void:\n    "nop"\n    """\n    nop\n    bogus x1\n    """\n'
    message, line, _ = _error(tmp_path, bad)
    assert message.startswith("the assembler for `aarch64-unknown-none` reports: ") and "nstruction" in message
    assert line == 6
    for register in ("{:x99}", "{a:x99}"):
        unknown = f'extern "asm" def f(a: int) -> void:\n    "nop // {{a}} {register}"\n'
        message, line, _ = _error(tmp_path, unknown)
        assert "x99" in message and line == 2


def test_parts_of_one_register(tmp_path):
    two = 'extern "asm" def f(a: u32, b: u64) -> void:\n    "nop // {a:w0} {b:x0}"\n'
    assert _error(tmp_path, two) == ("`b` cannot be in the same register as `a`", 1, 28)
    source = """
extern "asm" def f(a: u32, b: u64) -> void:
    "nop // {a:w0} {:x0} {b:x1} {:w1}"

extern "c" def start(a: u32, b: u64) -> u64:
    f(a, b)
    return u64(a) + b
"""
    compile_freestanding(source, "t.rw", tmp_path / "t.o", target=ARM)
    source = source.replace("//", "#").replace("a:w0", "a:eax").replace(":x0", ":al").replace("b:x1", "b:r8") \
        .replace(":w1", ":r8d")
    compile_freestanding(source, "t.rw", tmp_path / "t.o", target=X86)


def test_in_a_module(tmp_path):
    (tmp_path / "cpu.rw").write_text('extern "asm" def f() -> void:\n    "bogus"\n')
    main = tmp_path / "main.rw"
    main.write_text("import cpu\n\ndef main() -> int:\n    cpu.f()\n    return 0\n")
    with pytest.raises(CompileError) as e:
        compile_source(main.read_text(), str(main), output=tmp_path / "t")
    d = e.value.diagnostics[0]
    assert (Path(d.file).name, d.line) == ("cpu.rw", 2)


def test_repl(tmp_path):
    function = FUNCTIONS[host_arch()].split("\n\n")[0].strip()
    r = subprocess.run([sys.executable, "-m", "rwc.cli", "repl"], cwd=REPO, capture_output=True, text=True, timeout=120,
                       input=f'{function}\n\nadd(40, 2)\n\nextern "asm" def bad() -> void:\n    "bogus"\n\nadd(1, 2)\n',
                       env={**os.environ, "HOME": str(tmp_path)})
    assert r.stdout == "42\n3\n", r.stderr
    assert "the assembler for" in r.stderr and "<input 3>:2:5" in r.stderr
