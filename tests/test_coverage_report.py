import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "coverage_report.py"


def run(tmp_path, *reports):
    paths = []
    for i, (total, files) in enumerate(reports):
        p = tmp_path / f"{i}.json"
        p.write_text(json.dumps({
            "totals": {"percent_covered": total},
            "files": {n: {"summary": {"percent_covered": v}} for n, v in files.items()},
        }))
        paths.append(str(p))
    return subprocess.run([sys.executable, str(SCRIPT), *paths], check=True, capture_output=True, text=True).stdout


def test_against_main(tmp_path):
    out = run(tmp_path, (95.5, {"a.py": 90.0, "b.py": 80.0, "new.py": 70.0}),
              (96.0, {"a.py": 90.001, "b.py": 85.0, "old.py": 1.0}))
    assert "### Coverage: 95.50% (-0.50 from main)" in out
    assert "| `b.py` | 85.00% | 80.00% | -5.00 |" in out
    assert "| `new.py` | new | 70.00% | |" in out
    assert "| `old.py` | 1.00% | removed | |" in out
    assert "a.py" not in out


def test_unchanged_and_without_main(tmp_path):
    same = (96.0, {"a.py": 90.0})
    assert "No file changed its coverage." in run(tmp_path, same, same)
    assert "no report of main" in run(tmp_path, same)
