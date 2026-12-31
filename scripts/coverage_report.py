#!/usr/bin/env python3
"""Compare two `coverage json` reports and print Markdown.

    coverage_report.py HEAD.json [BASE.json]

BASE is the report of the latest main build; without it only HEAD is shown.
"""

import json
import sys


def load(path: str) -> tuple[float, dict[str, float]]:
    with open(path) as f:
        data = json.load(f)
    files = {name: f["summary"]["percent_covered"] for name, f in data["files"].items()}
    return data["totals"]["percent_covered"], files


def delta(head: float, base: float) -> str:
    d = round(head, 2) - round(base, 2)
    return "±0.00" if abs(d) < 0.005 else f"{d:+.2f}"


def report(head_path: str, base_path: str | None) -> str:
    total, files = load(head_path)
    if base_path is None:
        return f"### Coverage: {total:.2f}%\n\nThere is no report of main to compare with.\n"
    base_total, base_files = load(base_path)
    out = [f"### Coverage: {total:.2f}% ({delta(total, base_total)} from main)", ""]
    rows = []
    for name in sorted(files | base_files):
        head, base = files.get(name), base_files.get(name)
        if head is None:
            rows.append(f"| `{name}` | {base:.2f}% | removed | |")
        elif base is None:
            rows.append(f"| `{name}` | new | {head:.2f}% | |")
        elif delta(head, base) != "±0.00":
            rows.append(f"| `{name}` | {base:.2f}% | {head:.2f}% | {delta(head, base)} |")
    if rows:
        out += ["| File | main | this PR | change |", "|---|---|---|---|", *rows]
    else:
        out.append("No file changed its coverage.")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    print(report(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None), end="")
