"""`rwc build --freestanding` (spec 131)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rwc.diagnostics import CompileError
from rwc.driver import compile_freestanding

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "examples" / "kernel"
TARGETS = ["aarch64-unknown-none", "x86_64-unknown-none"]

ENTRY = 'extern "c" def start(n: int) -> int:\n'


def _symbols(tmp_path: Path, source: str, target: str, **options) -> dict[str, str]:
    """The symbols of the object file, with the letter that nm gives them."""
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    if nm is None:
        pytest.skip("needs nm")
    out = tmp_path / "t.o"
    compile_freestanding(source, str(tmp_path / "t.rw"), out, target=target, **options)
    assert out.read_bytes()[:4] == b"\x7fELF"
    r = subprocess.run([nm, out], capture_output=True, text=True, check=True)
    return {line.split()[-1]: line.split()[-2] for line in r.stdout.splitlines()}


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("options", [{}, {"opt_level": 0}, {"debug": True}])
def test_nothing_is_missing(tmp_path, target, options):
    got = _symbols(tmp_path, '''
enum Color:
    Red
    Green

def pick(n: int) -> Option[Color]:
    return Some(Color.Green) if n > 3 else None

def first[T](a: T, b: T) -> T:
    return a

def other() -> void:
    print("only for programs with a runtime")

''' + ENTRY + '''    total = 0
    for i in range(n):
        total += i / n
    match pick(total):
        case Some(c):
            total += 1 if c == Color.Green else 2
        case None:
            pass
    assert total != 7, "seven"
    text = "abc" if n > 1 else "abd"
    if text == "abd" or len(text) > 5:
        panic(text)
    return first(total, 0) + byte_at(text, n)
''', target, **options)
    assert got["start"] == "T"
    assert [name for name, kind in got.items() if kind == "U"] == []
    assert not any("main" in name or "other" in name for name in got)


@pytest.mark.parametrize("target", TARGETS)
def test_records_need_an_allocator(tmp_path, target):
    record = ("class P:\n    x: int\n\n" + ENTRY
              + "    p = P(n)\n    f: Callable[[int], int] = lambda x: x + p.x\n    return f(n)\n")
    got = _symbols(tmp_path, record, target)
    assert [name for name, kind in got.items() if kind == "U"] == ["rw_alloc"]
    got = _symbols(tmp_path, 'extern "c" def rw_alloc(size: usize) -> ptr[u8]:\n    return ptr_from_addr(65536)\n\n'
                   + record, target)
    assert "U" not in got.values()


@pytest.mark.parametrize("body, feature", [
    ("    print(n)", "print"), ("    xs = [n]", "lists"), ("    d = {n: n}", "dicts"),
    ('    s = f"{n}"', "strings that are made at run time"), ('    s = "a" + "b"', "strings that are made at run time"),
    ("    spawn start(n)", "fibers"), ("    sleep(n)", "timers"), ("    m = mutex_new()", "locks"),
    ("    return time_ms()", "`time_ms`"),
])
def test_what_needs_the_runtime(tmp_path, body, feature):
    source = f"def helper(n: int) -> int:\n{body}\n    return 0\n\n{ENTRY}    return helper(n)\n"
    with pytest.raises(CompileError) as e:
        compile_freestanding(source, "t.rw", tmp_path / "t.o")
    d = e.value.diagnostics[0]
    assert d.message == f"`helper` uses {feature}, which a freestanding program does not have"
    assert (d.file, d.line) == ("t.rw", 1)


def test_a_function_that_is_a_value_counts(tmp_path):
    source = f"""def helper(n: int) -> int:
    print(n)
    return n

def apply(f: Callable[[int], int], n: int) -> int:
    return f(n)

{ENTRY}    return apply(helper, n)
"""
    with pytest.raises(CompileError, match="`helper` uses print"):
        compile_freestanding(source, "t.rw", tmp_path / "t.o")


def test_only_what_is_reached_counts(tmp_path):
    source = f"def helper() -> void:\n    print(1)\n\n{ENTRY}    return n\n"
    compile_freestanding(source, "t.rw", tmp_path / "t.o")


@pytest.mark.parametrize("target", TARGETS)
def test_address_zero_is_memory(tmp_path, target):
    objdump = shutil.which("llvm-objdump") or shutil.which("objdump")
    out = tmp_path / "t.o"
    compile_freestanding('extern "c" def start() -> void:\n    p: ptr[u32] = ptr_from_addr(0)\n    ptr_store(p, 77)\n',
                         "t.rw", out, target=target)
    r = subprocess.run([str(objdump), "-d", "--disassemble-symbols=start", out], capture_output=True, text=True)
    if objdump is None or r.returncode != 0:
        pytest.skip("needs the objdump of LLVM")
    assert "0x4d" in r.stdout and "ret" in r.stdout


def test_hooks_have_a_fixed_type(tmp_path):
    with pytest.raises(CompileError) as e:
        compile_freestanding('extern "c" def rw_alloc(n: int) -> ptr[u8]:\n    return ptr_null()\n', "t.rw",
                             tmp_path / "t.o")
    assert e.value.diagnostic.message == "`rw_alloc` must have the type `(u64) -> ptr[u8]`"


def test_command_line(tmp_path):
    def rwc(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "rwc.cli", "build", str(tmp_path / "t.rw"), *args],
                              capture_output=True, text=True, cwd=REPO)
    (tmp_path / "t.rw").write_text(ENTRY + "    return n\n")
    assert rwc("--freestanding").returncode == 0
    assert (tmp_path / "t.o").exists()
    for args in (["--target", "x86_64-unknown-none"], ["--freestanding", "-l", "m"],
                 ["--freestanding", "--incremental"]):
        assert rwc(*args).returncode == 2
    r = rwc("--freestanding", "--target", "nonsense")
    assert r.returncode == 1 and "cannot compile for `nonsense`" in r.stderr


# ---- in QEMU ----

def _boot(tmp_path: Path, source: str, name: str = "kernel") -> str:
    target = "aarch64-unknown-none"
    tools = [shutil.which(t) for t in ("qemu-system-aarch64", "ld.lld", "clang")]
    if None in tools:
        if os.environ.get("RW_TEST_QEMU"):
            pytest.fail("QEMU, lld, or clang is missing")
        pytest.skip("needs qemu-system-aarch64, ld.lld, and clang")
    qemu, lld, clang = map(str, tools)
    compile_freestanding(source, str(KERNEL / f"{name}.rw"), tmp_path / "kernel.o", target=target)
    subprocess.run([clang, f"--target={target}", "-c", KERNEL / "boot-aarch64.S", "-o", "boot.o"], check=True,
                   cwd=tmp_path)
    subprocess.run([lld, "-T", KERNEL / "kernel.ld", "boot.o", "kernel.o", "-o", "kernel.elf"], check=True,
                   cwd=tmp_path)
    r = subprocess.run([qemu, "-M", "virt", "-cpu", "cortex-a53", "-m", "128M", "-nographic", "-nic", "none",
                        "-kernel", "kernel.elf"], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return r.stdout.replace("\r", "")


def test_the_example_boots(tmp_path):
    source = (KERNEL / "kernel.rw").read_text()
    assert _boot(tmp_path, source) == "Hello from rw\none\n3 ticks of the timer\ndone\n"


def test_threads_take_turns(tmp_path):
    source = (KERNEL / "threads.rw").read_text()
    for _ in range(5):
        assert _boot(tmp_path, source, "threads") == (
            "two busy threads took turns\nsum of what two threads sent: 10100\n")


@pytest.mark.parametrize("line, end", [
    ("machine.put_number(1 / (machine.timer_frequency() - machine.timer_frequency()))",
     "panic: division by zero in kernel_main (line "),
    ('panic("no way")', "panic: no way\n"),
    ("ptr_store(machine.register(1 << 40, 0), 1)", "fault: reason 0x"),
])
def test_errors_in_a_kernel(tmp_path, line, end):
    source = (KERNEL / "kernel.rw").read_text()
    assert source.count('    machine.put_text("done\\n")\n') == 1
    out = _boot(tmp_path, source.replace('    machine.put_text("done\\n")\n', f"    {line}\n"))
    assert out.startswith("Hello from rw\n") and end in out and "done" not in out
