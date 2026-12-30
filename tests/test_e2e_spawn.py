"""spawn of any function, method, or function value (spec 86)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

# Many fibers return heap data while others allocate garbage, so collections
# run while results sit in finished fibers. Every value is checked.
STRESS = """
class Node:
    id: int
    tags: List[string]

class Maker:
    base: int

    def make(self, n: int) -> Result[Node, string]:
        tags: List[string] = []
        for i in range(20):
            tags = list_push(tags, str(self.base + n) + "-" + str(i))
        if n % 7 == 0:
            return Err("bad " + str(n))
        return Ok(Node(n, tags))

def garbage(n: int) -> List[string]:
    out: List[string] = []
    for i in range(n):
        out = list_push(out, "garbage " + str(i))
    return out

def main() -> int:
    bad = 0
    for round in range(20):
        m = Maker(round * 1000)
        extra = "r" + str(round)
        def tag(n: int) -> tuple[string, int]:
            return extra + ":" + str(n), n
        nodes: List[Future[Result[Node, string]]] = []
        pairs: List[Future[tuple[string, int]]] = []
        for i in range(50):
            nodes = list_push(nodes, spawn m.make(i))
            pairs = list_push(pairs, spawn tag(i))
            spawn garbage(200)
        junk = garbage(2000)
        gc_collect()
        rs = await_all(nodes)
        ps = await_all(pairs)
        for i in range(50):
            s, n = ps[i]
            assert s == extra + ":" + str(i) and n == i
            match rs[i]:
                case Ok(node):
                    assert node.id == i and len(node.tags) == 20
                    assert node.tags[19] == str(round * 1000 + i) + "-19"
                case Err(e):
                    assert e == "bad " + str(i)
                    bad += 1
        assert len(junk) == 2000
    print(bad)
    return 0
"""


def _build_and_run(src: Path, out: Path, opt: str, workers: str) -> subprocess.CompletedProcess:
    build = subprocess.run(
        [sys.executable, "-m", "rwc.cli", "build", str(src), "-o", str(out), f"-O{opt}"],
        cwd=REPO, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run([str(out)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "RW_WORKERS": workers})


@pytest.mark.parametrize("opt, workers", [("0", "1"), ("2", "4")])
def test_example(tmp_path, opt, workers):
    src = REPO / "examples" / "spawn_values.rw"
    run = _build_and_run(src, tmp_path / "a", opt, workers)
    assert (run.returncode, run.stderr) == (0, "")
    assert run.stdout == src.with_suffix(".rw.expected").read_text()


@pytest.mark.parametrize("opt", ["0", "2"])
def test_results_survive_collections(tmp_path, opt):
    src = tmp_path / "a.rw"
    src.write_text(STRESS)
    run = _build_and_run(src, tmp_path / "a", opt, "4")
    assert (run.returncode, run.stdout, run.stderr) == (0, "160\n", "")
