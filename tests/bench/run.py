#!/usr/bin/env python3
"""Benchmarks: run time of tests/bench/*.rw and compile time of rwc.

    uv run python tests/bench/run.py                       # this tree
    uv run python tests/bench/run.py --base ../rw-main     # compare with another

Each tree needs a built runtime (`make -C runtime`). With --base, the exit
status is 1 if something is more than 10% slower than in the base tree.

Both trees are measured in turns on the same machine, and the fastest run
counts: noise only ever makes a run slower. A result over the limit is
measured again with more runs before it counts.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
LIMIT = 1.10
# Differences below this many seconds are timer and process start noise.
MIN_DIFF = 0.010
# Programs whose compile time is measured: a small one and one with many modules.
COMPILE = [HERE / "fib.rw", REPO / "examples" / "web_app.rw"]


def timed(cmd: list[str], cwd: Path) -> float:
    # Not `timeout=`: with it, Python looks for the end only every 50 ms.
    start = time.perf_counter()
    with subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL) as proc:
        limit = threading.Timer(120, proc.kill)
        limit.start()
        status = proc.wait()
        took = time.perf_counter() - start
        limit.cancel()
    if status != 0:
        raise subprocess.CalledProcessError(status, cmd)
    return took


def rwc(*args: object) -> list[str]:
    # With `-m`, the package in the current directory (the tree) is used.
    return [sys.executable, "-m", "rwc.cli", *map(str, args)]


def measure(commands: dict[str, tuple[list[str], Path]], best: dict[str, float], rounds: int) -> None:
    """Run the command of each tree in turns; `best` keeps the fastest."""
    for _ in range(rounds):
        for tree, (cmd, cwd) in commands.items():
            best[tree] = min(best.get(tree, float("inf")), timed(cmd, cwd))


def slower(best: dict[str, float]) -> bool:
    return "base" in best and best["head"] > best["base"] * LIMIT and best["head"] - best["base"] > MIN_DIFF


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head", type=Path, default=REPO, help="the tree to measure")
    ap.add_argument("--base", type=Path, help="the tree to compare with")
    ap.add_argument("--rounds", type=int, default=7)
    args = ap.parse_args()
    trees = {"head": args.head.resolve()}
    if args.base:
        trees["base"] = args.base.resolve()

    with tempfile.TemporaryDirectory() as tmp:
        work: dict[str, dict[str, tuple[list[str], Path]]] = {}
        for src in sorted(HERE.glob("*.rw")):
            commands = {}
            for tree, path in trees.items():
                exe = Path(tmp) / f"{src.stem}-{tree}"
                built = subprocess.run(rwc("build", src, "-o", exe), cwd=path, capture_output=True, text=True)
                if built.returncode == 0:
                    commands[tree] = ([str(exe)], path)
                elif tree == "head":
                    sys.exit(f"cannot build {src.name}:\n{built.stderr}")
            work[f"run {src.stem}"] = commands
        for src in COMPILE:
            work[f"compile {src.stem}"] = {tree: (rwc("build", src, "-o", Path(tmp) / "out"), path)
                                           for tree, path in trees.items()}

        print("| benchmark | base | this tree | change |\n|---|---|---|---|")
        bad = []
        for name, commands in work.items():
            best: dict[str, float] = {}
            measure(commands, best, args.rounds)
            if slower(best):
                measure(commands, best, 3 * args.rounds)
            head, base = best["head"], best.get("base")
            if slower(best):
                bad.append(name)
            was, change = (f"{base * 1000:.0f} ms", f"{(head / base - 1) * 100:+.1f}%") if base else ("-", "-")
            print(f"| {name} | {was} | {head * 1000:.0f} ms | {change}{' ❌' if slower(best) else ''} |", flush=True)
    if bad:
        print(f"\nMore than {LIMIT - 1:.0%} slower than the base: {', '.join(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
