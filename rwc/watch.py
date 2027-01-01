"""`rwc watch`: rebuild and rerun a program whenever its sources change
(spec 72)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from .diagnostics import CompileError, WarningPolicy
from .driver import compile_source
from .lockfile import LOCK
from .manifest import find_manifest, load_package

Snapshot = dict[str, float]


def _say(msg: str) -> None:
    print(f"rwc watch: {msg}", file=sys.stderr, flush=True)


def snapshot(entry: Path) -> Snapshot:
    """Modification times of every `.rw` file in the directories `entry` can
    import from, and of the manifests that name them (spec 105). The stdlib
    is left out, as it does not change while you edit. This covers modules
    that do not exist yet, and those that are directories (spec 117)."""
    snap: Snapshot = {}
    for p in _watched(entry.parent):
        try:
            snap[str(p)] = p.stat().st_mtime_ns
        except OSError:
            pass  # removed between glob and stat
    return snap


def _watched(entry_dir: Path) -> list[Path]:
    try:
        packages = load_package(entry_dir).walk()
        dirs = [d for p in packages for d in p.dirs]
        manifests = [p.manifest for p in packages if p.manifest]
        manifests += [m.with_name(LOCK) for m in manifests[:1]]
    except CompileError as e:
        # Wait for the manifest to be fixed: the nearest one and the one at fault.
        nearest = find_manifest(entry_dir)
        dirs = [entry_dir]
        manifests = [Path(e.diagnostics[0].file)] + ([nearest, nearest.with_name(LOCK)] if nearest else [])
    return [p for d in dirs for p in sorted([*d.glob("*.rw"), *d.glob("*/*.rw")])] + manifests


def _stop(proc: subprocess.Popen, grace: float = 2.0) -> None:
    """SIGTERM the child's process group, then SIGKILL it after `grace`
    seconds."""
    if proc.poll() is not None:
        return
    # killpg fails with ESRCH once the group is gone, and on macOS with
    # EPERM while its leader is an unreaped zombie; wait() settles both.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()


def watch(
    entry: Path,
    *,
    interval: float = 0.5,
    checked: bool = True,
    opt_level: int | None = None,
    report_error: Callable[[CompileError, str, Path], None],
    args: list[str] | None = None,
    warnings: WarningPolicy | None = None,
    link_libs: Sequence[str] = (),
    link_dirs: Sequence[str] = (),
) -> int:
    """Build and run `entry`; on every change to a file it can
    import, stop the running program and do it again. Runs until
    interrupted (Ctrl-C), then stops the program and returns 0."""
    args = args or []
    proc: subprocess.Popen | None = None
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td) / entry.stem
        try:
            while True:
                snap = snapshot(entry)
                proc = _start(entry, exe, checked, opt_level, report_error, args, warnings,
                              link_libs, link_dirs)
                reported = proc is None
                while True:
                    time.sleep(interval)
                    if proc is not None and not reported and proc.poll() is not None:
                        _say(f"exited with status {proc.returncode}; waiting for changes")
                        reported = True
                    if snapshot(entry) != snap:
                        break
                if proc is not None:
                    _stop(proc)
                _say("change detected; restarting")
        except KeyboardInterrupt:
            if proc is not None:
                _stop(proc)
            return 0


def _start(
    entry: Path,
    exe: Path,
    checked: bool,
    opt_level: int | None,
    report_error: Callable[[CompileError, str, Path], None],
    args: list[str],
    warnings: WarningPolicy | None = None,
    link_libs: Sequence[str] = (),
    link_dirs: Sequence[str] = (),
) -> subprocess.Popen | None:
    """Compile `entry` to `exe` and start it in its own process group.
    Returns None, after printing the error, when the source does not read
    or compile; with `--warn-as-error`, a warning counts as a failed
    compile."""
    try:
        source = entry.read_text(encoding="utf-8")
    except OSError as e:
        _say(f"cannot read {entry}: {e.strerror}; waiting for changes")
        return None
    try:
        compile_source(source, filename=str(entry), output=exe, checked=checked, opt_level=opt_level, warnings=warnings,
                       link_libs=link_libs, link_dirs=link_dirs, incremental=True)
    except CompileError as e:
        report_error(e, source, entry)
        _say("build failed; waiting for changes")
        return None
    _say(f"running {entry}")
    # A new session so _stop can signal everything the program spawned.
    return subprocess.Popen([str(exe), *args], start_new_session=True)
