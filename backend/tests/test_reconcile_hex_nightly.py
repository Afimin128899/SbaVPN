"""Nightly Hex reporting resumes from a private cursor and never writes to the provider."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from scripts import reconcile_hex_nightly as nightly


def response(*ids, code=0, follow=None):
    rows = [{"id": n, "result": "ok"} for n in ids]
    if code == 2:
        rows[-1]["result"] = "rate_limited"
    if code == 1:
        rows[0]["result"] = "different"
    return code, dict(mode="read-only", rows=rows, resume_after=follow)


def test_cursor_advances_across_bounded_batches_then_wraps(tmp_path):
    fetch = Mock(
        side_effect=[response(1, 2, follow=2), response(3, 4, code=1, follow=4)]
    )
    assert nightly.cycle(tmp_path, fetch, pages=2, limit=2) == 1
    assert [call.args for call in fetch.call_args_list] == [(0, 2), (2, 2)]
    cursor = tmp_path / "cursor"
    assert cursor.read_text() == "4\n"
    assert cursor.stat().st_mode & 0o777 == 0o600
    fetch = Mock(return_value=response(5, follow=5))
    assert nightly.cycle(tmp_path, fetch, pages=2, limit=2) == 0
    fetch.assert_called_once_with(4, 2)
    assert cursor.read_text() == "0\n"


def test_first_provider_error_stops_and_retries_failing_row_next_run(tmp_path):
    fetch = Mock(
        side_effect=[response(5, 6, follow=6), response(7, 8, code=2, follow=7)]
    )
    assert nightly.cycle(tmp_path, fetch, pages=4, limit=2) == 2
    assert fetch.call_count == 2
    assert (tmp_path / "cursor").read_text() == "7\n"
    fetch = Mock(return_value=response(8, follow=8))
    assert nightly.cycle(tmp_path, fetch, limit=2) == 0
    fetch.assert_called_once_with(7, 2)


def test_bad_response_does_not_consume_cursor_or_log_payload(tmp_path, capsys):
    nightly.save_cursor(tmp_path, 3)
    fetch = Mock(return_value=(0, {"mode": "repair", "rows": []}))
    with pytest.raises(ValueError):
        nightly.cycle(tmp_path, fetch)
    assert (tmp_path / "cursor").read_text() == "3\n"
    assert capsys.readouterr().out == ""


def test_docker_cli_has_no_write_flag():
    output = SimpleNamespace(returncode=0, stdout=b'{"mode":"read-only","rows":[]}')
    with patch.object(nightly.subprocess, "run", return_value=output) as call:
        assert nightly.read_page(7, 4)[0] == 0
    assert call.call_args.args[0][-4:] == ["--after-id", "7", "--limit", "4"]
    assert "--repair-local" not in call.call_args.args[0]
