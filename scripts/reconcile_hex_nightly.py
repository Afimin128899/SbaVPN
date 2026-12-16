"""Opt-in, report-only Hex comparison on a bounded daily cursor."""

import argparse
import fcntl
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CURSOR_MAX = 2**31 - 1


def read_page(after, limit):
    completed = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "backend",
            "python",
            "-m",
            "scripts.reconcile_hex",
            "--after-id",
            str(after),
            "--limit",
            str(limit),
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=180,
        check=False,
    )
    return completed.returncode, json.loads(completed.stdout)


def save_cursor(directory, value):
    fd, name = tempfile.mkstemp(prefix=".cursor.", dir=directory)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(f"{value}\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, directory / "cursor")
    finally:
        Path(name).unlink(missing_ok=True)


def cycle(directory, read=read_page, *, pages=4, limit=5):
    cursor_path = directory / "cursor"
    if cursor_path.is_symlink():
        raise ValueError("cursor must not be a symlink")
    after = int(cursor_path.read_text() if cursor_path.exists() else "0")
    if not 0 <= after <= CURSOR_MAX:
        raise ValueError("invalid cursor")
    drift = False
    for _ in range(pages):
        status, report = read(after, limit)
        if status not in (0, 1, 2) or report["mode"] != "read-only":
            raise ValueError("unexpected report")
        rows = report["rows"]
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("unexpected page")
        ids = [row["id"] for row in rows]
        if ids != sorted(set(ids)) or any(
            type(n) is not int or not after < n <= CURSOR_MAX for n in ids
        ):
            raise ValueError("unexpected result ids")
        # Only local record numbers and simple status names are logged; never raw provider JSON.
        for row in rows:
            outcome = row["result"]
            if not isinstance(outcome, str) or not re.fullmatch(
                r"[a-z_]{1,60}", outcome
            ):
                raise ValueError("unexpected result label")
            print(f"Hex reconciliation local_id={row['id']} result={outcome}")
        if status == 2:
            resume = ids[-2] if len(ids) > 1 else after
            if report.get("resume_after") != resume:
                raise ValueError("unexpected retry cursor")
            save_cursor(directory, resume)
            return 2
        drift |= status == 1
        if ids and report.get("resume_after") != ids[-1]:
            raise ValueError("unexpected next cursor")
        if len(ids) < limit:
            save_cursor(directory, 0)
            return int(drift)
        after = ids[-1]
        save_cursor(directory, after)
    return int(drift)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    args = parser.parse_args()
    directory = args.state_dir
    try:
        if not directory.is_absolute() or directory.is_symlink():
            raise ValueError("invalid state directory")
        info = directory.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("insecure state directory")
        fd = os.open(
            directory / "lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return cycle(directory)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print(
            "Hex reconciliation unavailable; stopped without advancing the failing page."
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
