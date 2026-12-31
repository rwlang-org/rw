"""The guides show code that runs.

Every page of docs/tutorial/ and docs/cookbook/ links to its programs in examples/. The programs
give the output next to them (`.expected`), and every ```rw and ```text block of a page is
part of one of its programs or of the output. The Japanese pages show the same
code.
"""

from __future__ import annotations

import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
GUIDES = ["cookbook", "tutorial"]
PAGES = [p for g in GUIDES for p in sorted((REPO / "docs" / g).glob("*.md")) if p.name != "README.md"]
DIRS = [REPO / "examples" / g for g in GUIDES]
PROGRAMS = sorted(p.with_suffix("") for d in DIRS for p in d.glob("*.rw.expected"))


def rwc(*args: object) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "rwc.cli", *map(str, args)],
                          cwd=REPO, capture_output=True, text=True, timeout=120)


def japanese(page: Path) -> Path:
    return REPO / "docs" / "ja" / page.relative_to(REPO / "docs")


def blocks(page: Path) -> list[tuple[str, str]]:
    return re.findall(r"^```(\w+)\n(.*?)^```$", page.read_text(), re.M | re.S)


def sources(page: Path) -> list[Path]:
    """The programs the page links to at its top."""
    line = page.read_text().split("\n")[2]
    found = [(page.parent / link).resolve() for link in re.findall(r"\]\(([^)]*\.rw)\)", line)]
    assert found, line
    return found


def contains(text: str, part: str) -> bool:
    """`part` is some consecutive lines of `text`, with all of them indented alike."""
    lines, want = text.splitlines(), part.splitlines()
    return any(textwrap.dedent("\n".join(lines[i:i + len(want)])).splitlines() == want for i in range(len(lines)))


@pytest.mark.parametrize("program", PROGRAMS, ids=lambda p: f"{p.parent.name}-{p.stem}")
def test_program(program):
    r = rwc("run", program)
    assert (r.returncode, r.stdout) == (0, Path(f"{program}.expected").read_text()), r.stderr


@pytest.mark.parametrize("directory", DIRS, ids=lambda d: d.name)
def test_directory(directory):
    for cmd in ("check", "test") if list(directory.glob("test_*.rw")) else ("check",):
        r = rwc(cmd, directory)
        assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("page", [*PAGES, *map(japanese, PAGES)], ids=lambda p: f"{p.parent.parent.name}-{p.stem}")
def test_page(page):
    code = [p.read_text() for p in sources(page)]
    outputs = [Path(f"{p}.expected").read_text() for p in sources(page) if Path(f"{p}.expected").exists()]
    for lang, text in blocks(page):
        assert lang in ("rw", "text", "sh")
        if lang != "sh":
            assert any(contains(t, text) for t in (code if lang == "rw" else outputs)), text


def test_translations_and_programs():
    for page in PAGES:
        assert blocks(japanese(page)) == blocks(page), page
    linked = {p for page in PAGES for p in sources(page)}
    assert linked == {p for d in DIRS for p in d.glob("*.rw")}


def test_links():
    for page in [p for g in GUIDES for d in ("docs", "docs/ja") for p in (REPO / d / g).glob("*.md")]:
        for link in re.findall(r"\]\((?!https?:|#)([^)#]*)", page.read_text()):
            assert (page.parent / link).exists(), f"{page}: {link}"


def test_command_line_recipe(tmp_path):
    exe = tmp_path / "word_count"
    assert rwc("build", REPO / "examples" / "cookbook" / "word_count.rw", "-o", exe).returncode == 0
    (tmp_path / "a.txt").write_text("one two\tthree\n\nfour")
    (tmp_path / "empty").write_text("")

    def run(*args: str, stdin: str = "") -> tuple[int, str, str]:
        r = subprocess.run([str(exe), *args], input=stdin, cwd=tmp_path, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout, r.stderr

    assert run("a.txt") == (0, "      4 a.txt\n", "")
    assert run("-l", "a.txt", "empty") == (0, "      3 a.txt\n      0 empty\n", "")
    assert run(stdin="two words\n") == (0, "      2 -\n", "")
    assert run("missing", "a.txt") == (1, "      4 a.txt\n", "word_count: cannot read missing\n")
    status, out, err = run("-x")
    assert (status, out) == (2, "") and err.startswith("word_count: unknown option -x\nusage:")
