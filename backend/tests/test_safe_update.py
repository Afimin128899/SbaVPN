"""Exercise the deployment entry point with disposable repos and a Docker recorder."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "safe-update.sh"
BRANCH = "dot/rubles-097"


def git(root, *args):
    return subprocess.check_output(
        ("git", "-C", str(root), *args), text=True, stderr=subprocess.STDOUT
    ).strip()


@pytest.mark.parametrize(
    ("case", "result"),
    [
        ("expected_mismatch", "rejected"),
        ("current", "unchanged"),
        ("healthy", "updated"),
        ("unhealthy", "rolled_back"),
        ("unknown_migration", "left_for_operator"),
        ("compose_changed", "left_for_operator"),
    ],
)
def test_safe_update(tmp_path, case, result):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-b", BRANCH)
    git(upstream, "config", "user.email", "sba-tests@example.invalid")
    git(upstream, "config", "user.name", "SbaVPN test")
    for folder in ("bot", "scripts", "migrations"):
        (upstream / folder).mkdir()
    (upstream / ".gitignore").write_text(".env\n")
    (upstream / "bot/main.py").write_text('VERSION = "0.9.16"\n')
    (upstream / "docker-compose.yml").write_text("services: {}\n")
    (upstream / "scripts/update-vpn.sh").write_text("exit 0\n")
    git(upstream, "add", ".")
    git(upstream, "commit", "-m", "baseline")
    old = git(upstream, "rev-parse", "HEAD")

    checkout = tmp_path / "checkout"
    git(tmp_path, "clone", "--branch", BRANCH, str(upstream), str(checkout))
    (checkout / ".env").write_text("SBA_LINKS_SERVICE=1\n")

    if case != "current":
        version = "0.9.18" if case == "unknown_migration" else "0.9.17"
        (upstream / "bot/main.py").write_text(f'VERSION = "{version}"\n')
        (upstream / "migrations/012.py").write_text("# Additive migration\n")
        if case == "compose_changed":
            (upstream / "docker-compose.yml").write_text("# Runtime layout changed\n")
        if case not in {"expected_mismatch", "healthy"}:
            (upstream / "scripts/update-vpn.sh").write_text("exit 1\n")
        git(upstream, "add", ".")
        git(upstream, "commit", "-m", "test update")

    new = git(upstream, "rev-parse", "HEAD")
    fake = tmp_path / "docker"
    fake.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$*" >> "$SBA_DOCKER_LOG"\n'
        'case "$1 $2" in\n'
        '  "compose ps") echo container-id ;;\n'
        '  "inspect --format") echo image-id ;;\n'
        'esac\n'
    )
    fake.chmod(0o700)
    log = tmp_path / "docker.log"
    log.touch()
    run = subprocess.run(
        ("bash", str(SCRIPT), "--expect", old if case == "expected_mismatch" else new),
        cwd=checkout,
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "SBA_DOCKER_LOG": str(log),
        },
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert run.returncode == (0 if result in {"updated", "unchanged"} else 1), run.stderr
    assert git(checkout, "rev-parse", "HEAD") == (
        old if result in {"rejected", "unchanged", "rolled_back"} else new
    )
    commands = log.read_text()
    assert ("compose --profile links up" in commands) == (result == "rolled_back")
    assert ("image tag image-id sbavpn-api:rollback-" in commands) == (
        result in {"updated", "rolled_back", "left_for_operator"}
    )
    assert "postgres" not in commands
    assert "pg_restore" not in commands
    assert (checkout / ".env").read_text() == "SBA_LINKS_SERVICE=1\n"
