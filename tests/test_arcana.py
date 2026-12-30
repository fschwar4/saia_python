"""Tests for saia_python.arcana — generate_index transport-error handling."""

import http.server
import os
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock

import pytest
import requests

import saia_python
from saia_python import arcana as arcana_module
from saia_python._http import RetryPolicy
from saia_python.arcana import ArcanaService
from saia_python.exceptions import APIError, RateLimitError


def _make_service() -> ArcanaService:
    """Build an ArcanaService with a mocked session (no real HTTP)."""
    svc = ArcanaService.__new__(ArcanaService)
    svc._session = MagicMock()
    svc._session.headers = {}  # real dict so new_session_like(...).headers.update works
    svc._base_url = "https://example.com/v1"
    svc._arcana_base = "https://example.com/v1/arcanas/api/v1"
    svc._api_key = "test"
    svc._timeout = (10.0, 60.0)
    svc._retry = RetryPolicy()
    return svc


def _get_response(status: str) -> MagicMock:
    """Build a `GET /arcana/{name}` response with the given index_status."""
    resp = MagicMock()
    resp.status_code = 200
    resp.ok = True
    resp.json.return_value = {
        "name": "my-arcana",
        "index_info": {"index_status": status},
    }
    return resp


def _http_error_response(status_code: int, text: str) -> MagicMock:
    """Build a non-OK HTTP response (e.g. 500, 504)."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = False
    resp.text = text
    resp.headers = {}
    resp.json.side_effect = ValueError("no json body")
    return resp


def _resp_429(*, reset=None, remaining_hour=None) -> MagicMock:
    """Build a 429 response, optionally carrying a reset / window header."""
    resp = MagicMock()
    resp.status_code = 429
    resp.ok = False
    resp.text = "rate limited"
    headers = {}
    if reset is not None:
        headers["ratelimit-reset"] = reset
    if remaining_hour is not None:
        headers["x-ratelimit-remaining-hour"] = remaining_hour
    resp.headers = headers
    resp.json.return_value = {"detail": "rate limited"}
    return resp


class TestControlPlaneRetry:
    """Phase 3 — control-plane calls share the execute() seam: idempotent reads
    inherit the retry policy, mutations never auto-retry, and heartbeat opts out.

    No real sleeps here: each case fails fast (mutation / opted-out / long
    window), so the retry-with-wait path stays covered by test_transport_policy.
    """

    def test_mutation_not_retried_on_429(self):
        svc = _make_service()
        # A normally-retryable 429 (reset within cap) — but create is a mutation,
        # so it must surface immediately, with no retry and no sleep.
        svc._session.post.return_value = _resp_429(reset="5")
        with pytest.raises(RateLimitError):
            svc.create("kb", append_uuid=False)
        assert svc._session.post.call_count == 1

    def test_heartbeat_does_not_retry_429(self):
        svc = _make_service()
        svc._session.get.return_value = _resp_429(reset="5")
        assert svc.heartbeat() is False
        assert svc._session.get.call_count == 1

    def test_idempotent_read_fails_fast_on_long_window(self):
        svc = _make_service()
        # GET is idempotent, but a zeroed hour window can't be timed → fail fast.
        svc._session.get.return_value = _resp_429(remaining_hour="0")
        with pytest.raises(RateLimitError):
            svc.list()
        assert svc._session.get.call_count == 1


class TestGenerateIndexTransportErrors:
    """The trigger POST commonly drops mid-flight — verify the poll loop kicks in."""

    def test_connection_error_falls_through_to_poll(self):
        """RemoteDisconnected wrapped in ConnectionError → sanity GET + poll to terminal."""
        svc = _make_service()
        svc._session.post.side_effect = requests.exceptions.ConnectionError(
            "('Connection aborted.', RemoteDisconnected("
            "'Remote end closed connection without response'))"
        )
        svc._session.get.side_effect = [
            _get_response("PENDING"),  # sanity check after POST
            _get_response("PENDING"),  # first poll iteration
            _get_response("INDEXED"),  # second poll iteration → terminal
        ]
        result = svc.generate_index(
            "my-arcana",
            poll_interval=0,
            timeout=10,
        )
        assert result["index_info"]["index_status"] == "INDEXED"
        assert svc._session.get.call_count == 3

    def test_read_timeout_falls_through_to_poll(self):
        """requests.exceptions.ReadTimeout → sanity GET + poll to terminal."""
        svc = _make_service()
        svc._session.post.side_effect = requests.exceptions.ReadTimeout(
            "HTTPConnectionPool: Read timed out."
        )
        svc._session.get.side_effect = [
            _get_response("PENDING"),
            _get_response("INDEXED"),
        ]
        result = svc.generate_index(
            "my-arcana",
            poll_interval=0,
            timeout=10,
        )
        assert result["index_info"]["index_status"] == "INDEXED"

    def test_504_gateway_timeout_falls_through_to_poll(self):
        """APIError(504) from nginx → poll to terminal (no sanity check needed)."""
        svc = _make_service()
        svc._session.post.return_value = _http_error_response(
            504, "504 Gateway Timeout"
        )
        svc._session.get.side_effect = [
            _get_response("PENDING"),
            _get_response("INDEXED"),
        ]
        result = svc.generate_index(
            "my-arcana",
            poll_interval=0,
            timeout=10,
        )
        assert result["index_info"]["index_status"] == "INDEXED"
        assert svc._session.get.call_count == 2

    def test_real_connection_error_propagates(self):
        """Server genuinely down: sanity GET also fails → original error propagates."""
        svc = _make_service()
        svc._session.post.side_effect = requests.exceptions.ConnectionError(
            "Connection aborted."
        )
        svc._session.get.side_effect = requests.exceptions.ConnectionError(
            "Connection refused — server is down"
        )
        with pytest.raises(requests.exceptions.ConnectionError):
            svc.generate_index("my-arcana", poll_interval=0, timeout=10)

    def test_non_504_api_error_propagates(self):
        """500 Internal Server Error is a real failure — no polling, raises immediately."""
        svc = _make_service()
        svc._session.post.return_value = _http_error_response(
            500, "500 Internal Server Error"
        )
        with pytest.raises(APIError) as exc_info:
            svc.generate_index("my-arcana", poll_interval=0, timeout=10)
        assert exc_info.value.status_code == 500
        assert svc._session.get.call_count == 0

    def test_successful_post_polls_to_terminal(self):
        """Happy path: POST returns 200 → poll to terminal."""
        svc = _make_service()
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.ok = True
        svc._session.post.return_value = post_resp
        svc._session.get.side_effect = [
            _get_response("PENDING"),
            _get_response("INDEXED"),
        ]
        result = svc.generate_index(
            "my-arcana",
            poll_interval=0,
            timeout=10,
        )
        assert result["index_info"]["index_status"] == "INDEXED"

    def test_timeout_raised_when_indexing_never_completes(self):
        """If status never reaches terminal, TimeoutError after `timeout` seconds."""
        svc = _make_service()
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.ok = True
        svc._session.post.return_value = post_resp
        # Always return PENDING — never terminal
        svc._session.get.return_value = _get_response("PENDING")
        with pytest.raises(TimeoutError, match="did not complete"):
            svc.generate_index("my-arcana", poll_interval=0, timeout=0)

    def test_transient_poll_timeout_is_tolerated(self):
        """A dropped/slow individual poll GET must not abort a still-building
        reindex — retry on the next poll, bounded by the overall timeout."""
        svc = _make_service()
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.ok = True
        svc._session.post.return_value = post_resp
        svc._session.get.side_effect = [
            requests.exceptions.ReadTimeout("transient poll blip"),  # tolerated
            _get_response("PENDING"),
            _get_response("INDEXED"),
        ]
        result = svc.generate_index("my-arcana", poll_interval=0, timeout=10)
        assert result["index_info"]["index_status"] == "INDEXED"
        assert svc._session.get.call_count == 3

    def test_persistent_poll_timeout_reports_last_error(self):
        """If polls keep timing out until the deadline, the TimeoutError surfaces
        the transport error instead of a misleading empty 'Last status'."""
        svc = _make_service()
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.ok = True
        svc._session.post.return_value = post_resp
        svc._session.get.side_effect = requests.exceptions.ReadTimeout(
            "poll read timed out"
        )
        with pytest.raises(TimeoutError) as exc_info:
            svc.generate_index("my-arcana", poll_interval=0.01, timeout=0.05)
        msg = str(exc_info.value)
        assert "did not complete" in msg
        assert "poll read timed out" in msg  # the transport error is surfaced
        assert "Last status" not in msg  # never got a successful status read


def test_generate_index_wait_false_uses_dedicated_session(monkeypatch):
    """wait=False fires the trigger on its OWN Session (not the shared one)
    and closes it, so it never races the caller's polling get()s."""
    svc = _make_service()
    created_sessions = []

    class _FakeSession:
        def __init__(self):
            created_sessions.append(self)
            self.headers = {}
            self.posted = False
            self.closed = False

        def post(self, *args, **kwargs):
            self.posted = True
            resp = MagicMock()
            resp.status_code = 200
            resp.ok = True
            return resp

        def close(self):
            self.closed = True

    class _SyncThread:
        """Run the worker synchronously so the test is deterministic."""

        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(requests, "Session", _FakeSession)
    monkeypatch.setattr(threading, "Thread", _SyncThread)

    result = svc.generate_index("my-arcana", wait=False)

    assert result is None
    assert len(created_sessions) == 1
    assert created_sessions[0].posted is True
    assert created_sessions[0].closed is True
    # The shared client Session was NOT used for the background trigger.
    svc._session.post.assert_not_called()


@pytest.mark.parametrize(
    "trigger, check, logged",
    [
        (_http_error_response(401, "no access to my-arcana"), None, "HTTP 401"),
        (
            requests.exceptions.ConnectionError("host/my-arcana refused"),
            requests.exceptions.ConnectionError("host/my-arcana refused"),
            "ConnectionError",
        ),
        # As with wait=True, these two are normal while a large index is built.
        (_http_error_response(504, "gateway timeout"), None, None),
        (requests.exceptions.ReadTimeout("slow"), _get_response("PENDING"), None),
    ],
    ids=["refused", "unreachable", "gateway-timeout", "answer-held-back"],
)
def test_generate_index_wait_false_logs_a_failure(
    trigger, check, logged, monkeypatch, caplog
):
    session = MagicMock()
    session.post.side_effect = [trigger]
    session.get.side_effect = [check]
    monkeypatch.setattr(arcana_module, "new_session_like", lambda _: session)

    assert _make_service().generate_index("owner/my-arcana", wait=False) is None
    arcana_module._finish_index_threads()

    session.close.assert_called_once()
    messages = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(messages) == (1 if logged else 0)
    for message in messages:
        assert f"({logged})" in message
        assert "my-arcana" not in message  # logs get shared


def test_generate_index_wait_false_arrives_when_the_program_ends():
    """The interpreter stops daemon threads, once before the request was sent."""
    arrived = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            arrived.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        script = (
            "import saia_python\n"
            f"client = saia_python.SAIAClient(api_key='k', base_url={url!r})\n"
            "client.arcana.generate_index('kb', wait=False)\n"
        )
        subprocess.run(
            [sys.executable, "-W", "ignore", "-c", script], check=True, timeout=30
        )
    finally:
        server.shutdown()
        server.server_close()
    assert arrived == ["/v1/arcanas/api/v1/arcana/kb/generate-index"]


def test_the_end_of_the_program_waits_only_so_long(monkeypatch):
    monkeypatch.setattr(arcana_module, "_EXIT_WAIT", 0.05)
    release = threading.Event()
    threads = {threading.Thread(target=release.wait, daemon=True) for _ in range(3)}
    monkeypatch.setattr(arcana_module, "_index_threads", threads)
    for thread in threads:
        thread.start()
    start = time.monotonic()
    arcana_module._finish_index_threads()
    waited = time.monotonic() - start
    release.set()
    assert 0.04 < waited < 5  # all of them together, not each


def _ok_response() -> MagicMock:
    """A successful upload/delete response (200, small JSON body)."""
    resp = MagicMock()
    resp.status_code = 200
    resp.ok = True
    resp.headers = {}
    resp.json.return_value = {"status": "ok"}
    return resp


def _same_name_twice(root) -> list:
    """Create ``2025/report.md`` and ``2026/report.md`` below ``root``."""
    paths = [root / year / "report.md" for year in ("2025", "2026")]
    for path in paths:
        path.parent.mkdir()
        path.write_text(path.parent.name)
    return paths


class TestUploadFiles:
    """ArcanaService.upload_files — upload an explicit, caller-chosen list."""

    def test_uploads_explicit_list_with_put_by_default(self, tmp_path):
        svc = _make_service()
        svc._session.put.return_value = _ok_response()
        f1 = tmp_path / "a.txt"
        f1.write_text("a")
        f2 = tmp_path / "b.txt"
        f2.write_text("b")
        results = svc.upload_files("my-arcana", [f1, f2])
        assert [r["status"] for r in results] == ["uploaded", "uploaded"]
        assert [r["file"] for r in results] == ["a.txt", "b.txt"]
        assert svc._session.put.call_count == 2
        svc._session.post.assert_not_called()

    def test_overwrite_false_uses_post(self, tmp_path):
        svc = _make_service()
        svc._session.post.return_value = _ok_response()
        f1 = tmp_path / "a.txt"
        f1.write_text("a")
        results = svc.upload_files("my-arcana", [f1], overwrite=False)
        assert results[0]["status"] == "uploaded"
        assert svc._session.post.call_count == 1
        svc._session.put.assert_not_called()

    def test_missing_file_recorded_as_failed(self, tmp_path):
        svc = _make_service()
        svc._session.put.return_value = _ok_response()
        results = svc.upload_files("my-arcana", [tmp_path / "nope.txt"])
        assert results[0]["status"] == "failed"
        assert "error" in results[0]

    def test_same_name_in_two_folders_is_refused_before_any_upload(self, tmp_path):
        svc = _make_service()
        paths = _same_name_twice(tmp_path)
        with pytest.raises(ValueError, match=r"report\.md"):
            svc.upload_files("my-arcana", paths)
        svc._session.put.assert_not_called()

    def test_the_same_path_twice_is_not_a_clash(self, tmp_path):
        svc = _make_service()
        svc._session.put.return_value = _ok_response()
        path = tmp_path / "a.txt"
        path.write_text("a")
        results = svc.upload_files("my-arcana", [path, path])
        assert [r["status"] for r in results] == ["uploaded", "uploaded"]


class TestUploadDirectory:
    """ArcanaService.upload_directory — arcana file names are flat."""

    @pytest.mark.parametrize("overwrite", [False, True])
    def test_same_name_in_two_folders_is_refused_before_any_upload(
        self, tmp_path, overwrite
    ):
        svc = _make_service()
        _same_name_twice(tmp_path)
        with pytest.raises(ValueError, match=r"2025.*report\.md.*2026.*report\.md"):
            svc.upload_directory(
                "my-arcana", tmp_path, recursive=True, overwrite=overwrite
            )
        svc._session.post.assert_not_called()
        svc._session.put.assert_not_called()

    def test_setup_from_directory_checks_the_files_before_creating(self, tmp_path):
        svc = _make_service()
        svc.create = MagicMock()
        _same_name_twice(tmp_path)
        with pytest.raises(ValueError, match=r"report\.md"):
            svc.setup_from_directory("KB", tmp_path, pattern="**/*.md")
        with pytest.raises(FileNotFoundError):
            svc.setup_from_directory("KB", tmp_path / "missing")
        svc.create.assert_not_called()


class TestSyncDirectory:
    """ArcanaService.sync_directory — caller-defined select() policy."""

    def test_classifies_and_indexes_once(self, tmp_path):
        svc = _make_service()
        (tmp_path / "new.txt").write_text("n")
        (tmp_path / "changed.txt").write_text("c")
        (tmp_path / "same.txt").write_text("s")
        svc.list_files = MagicMock(
            return_value=[
                {"name": "changed.txt"},
                {"name": "same.txt"},
                {"name": "orphan.txt"},
            ]
        )
        svc.upload = MagicMock(return_value={"status": "ok"})
        svc.delete_file = MagicMock(return_value=None)
        svc.generate_index = MagicMock(
            return_value={"index_info": {"index_status": "INDEXED"}}
        )

        def select(path, remote):
            if remote is None:
                return "upload"
            return "replace" if path.name == "changed.txt" else "skip"

        report = svc.sync_directory("my-arcana", tmp_path, select=select, prune=True)

        assert set(report["uploaded"]) == {"new.txt"}
        assert set(report["replaced"]) == {"changed.txt"}
        assert set(report["skipped"]) == {"same.txt"}
        assert set(report["deleted"]) == {"orphan.txt"}
        assert report["index"] == {"index_info": {"index_status": "INDEXED"}}
        overwrite_by_file = {
            c.args[1].name: c.kwargs.get("overwrite") for c in svc.upload.call_args_list
        }
        assert overwrite_by_file == {"new.txt": False, "changed.txt": True}
        svc.delete_file.assert_called_once_with("my-arcana", "orphan.txt")
        svc.generate_index.assert_called_once()

    def test_no_changes_skips_index(self, tmp_path):
        svc = _make_service()
        (tmp_path / "a.txt").write_text("a")
        svc.list_files = MagicMock(return_value=[{"name": "a.txt"}])
        svc.upload = MagicMock()
        svc.generate_index = MagicMock()
        report = svc.sync_directory("my-arcana", tmp_path, select=lambda p, r: "skip")
        assert report["skipped"] == ["a.txt"]
        svc.upload.assert_not_called()
        svc.generate_index.assert_not_called()

    def test_index_false_suppresses_indexing(self, tmp_path):
        svc = _make_service()
        (tmp_path / "a.txt").write_text("a")
        svc.list_files = MagicMock(return_value=[])
        svc.upload = MagicMock(return_value={"status": "ok"})
        svc.generate_index = MagicMock()
        report = svc.sync_directory(
            "my-arcana", tmp_path, select=lambda p, r: "upload", index=False
        )
        assert report["uploaded"] == ["a.txt"]
        svc.generate_index.assert_not_called()

    def test_prune_false_keeps_orphans(self, tmp_path):
        svc = _make_service()
        (tmp_path / "a.txt").write_text("a")
        svc.list_files = MagicMock(return_value=[{"name": "orphan.txt"}])
        svc.upload = MagicMock(return_value={"status": "ok"})
        svc.delete_file = MagicMock()
        svc.generate_index = MagicMock(return_value=None)
        report = svc.sync_directory("my-arcana", tmp_path, select=lambda p, r: "upload")
        assert report["deleted"] == []
        svc.delete_file.assert_not_called()

    def test_bad_select_return_raises(self, tmp_path):
        svc = _make_service()
        (tmp_path / "a.txt").write_text("a")
        svc.list_files = MagicMock(return_value=[])
        with pytest.raises(ValueError, match="select"):
            svc.sync_directory("my-arcana", tmp_path, select=lambda p, r: "bogus")

    @staticmethod
    def _prune(directory, remote_names, **kwargs) -> list[str]:
        """Prune with everything else skipped; return the names deleted."""
        svc = _make_service()
        svc.list_files = MagicMock(return_value=[{"name": n} for n in remote_names])
        svc.delete_file = MagicMock(return_value=None)
        report = svc.sync_directory(
            "my-arcana",
            directory,
            select=lambda p, r: "skip",
            prune=True,
            index=False,
            **kwargs,
        )
        assert report["deleted"] == [c.args[1] for c in svc.delete_file.call_args_list]
        return report["deleted"]

    def test_prune_leaves_files_outside_the_pattern_alone(self, tmp_path):
        (tmp_path / "a.md").write_text("a")
        (tmp_path / "manual.pdf").write_text("m")
        remote = ["a.md", "gone.md", "manual.pdf", "gone.pdf"]
        assert self._prune(tmp_path, remote, pattern="*.md") == ["gone.md"]

    def test_prune_understands_a_pattern_with_folders(self, tmp_path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "a.md").write_text("a")
        (tmp_path / "top.md").write_text("t")
        # top.md is not selected by the pattern, but it does exist locally.
        remote = ["a.md", "top.md", "gone.md", "gone.pdf"]
        assert self._prune(tmp_path, remote, pattern="sub/*.md") == ["gone.md"]
        assert self._prune(tmp_path, remote, pattern="**/*.md") == ["gone.md"]

    def test_prune_works_without_files_at_the_top_level(self, tmp_path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "a.md").write_text("a")
        remote = ["a.md", "gone.md"]
        assert self._prune(tmp_path, remote, pattern="sub/*.md") == ["gone.md"]

    def test_same_name_in_two_folders_is_refused_before_any_request(self, tmp_path):
        svc = _make_service()
        svc.list_files = MagicMock()
        select = MagicMock()
        _same_name_twice(tmp_path)
        with pytest.raises(ValueError, match=r"report\.md"):
            svc.sync_directory("my-arcana", tmp_path, select=select, recursive=True)
        svc.list_files.assert_not_called()
        select.assert_not_called()


class TestDefaultTimeout:
    """Every ARCANA control-plane call must carry a timeout so a server that
    accepts a request but never responds raises instead of hanging forever
    (``requests.Session`` has no native default timeout)."""

    def test_default_timeout_injected_when_unset(self):
        svc = _make_service()
        svc._session.delete.return_value = _ok_response()
        svc.delete_file("my-arcana", "f.txt")
        assert svc._session.delete.call_args.kwargs["timeout"] == (10.0, 60.0)

    def test_explicit_call_timeout_is_preserved(self):
        # heartbeat passes its own timeout=10; the default must not clobber it.
        svc = _make_service()
        resp = MagicMock()
        resp.status_code = 204
        svc._session.get.return_value = resp
        assert svc.heartbeat() is True
        assert svc._session.get.call_args.kwargs["timeout"] == 10

    def test_configured_timeout_is_used(self):
        svc = _make_service()
        svc._timeout = (3.0, 12.0)
        svc._session.get.return_value = _ok_response()
        svc.list_files("my-arcana")
        assert svc._session.get.call_args.kwargs["timeout"] == (3.0, 12.0)

    def test_timeout_propagates_from_single_call(self):
        """A single-file method does not swallow the timeout — it propagates."""
        svc = _make_service()
        svc._session.delete.side_effect = requests.exceptions.ReadTimeout(
            "read timed out"
        )
        with pytest.raises(requests.exceptions.ReadTimeout):
            svc.delete_file("my-arcana", "f.txt")

    def test_batch_records_timeout_per_file_and_continues(self, tmp_path):
        """In a batch, a per-file timeout is recorded and the loop carries on —
        it neither hangs nor aborts the whole batch (the reported repro)."""
        svc = _make_service()
        (tmp_path / "a.txt").write_text("a")
        (tmp_path / "b.txt").write_text("b")
        svc._session.delete.side_effect = [
            requests.exceptions.ReadTimeout("read timed out"),
            _ok_response(),
        ]
        results = svc.delete_directory("my-arcana", tmp_path)
        by_file = {r["file"]: r["status"] for r in results}
        assert by_file == {"a.txt": "failed", "b.txt": "deleted"}
        failed = next(r for r in results if r["status"] == "failed")
        assert "read timed out" in failed["error"]


class TestUploadTimeout:
    """The connect part of a timeout also limits sending the body, so the 10
    seconds of the management default are too few for a file."""

    _UPLOADS = {
        "upload": lambda svc, d, **kw: svc.upload("kb", d / "a.md", **kw),
        "replace": lambda svc, d, **kw: svc.upload(
            "kb", d / "a.md", overwrite=True, **kw
        ),
        "files": lambda svc, d, **kw: svc.upload_files("kb", d.iterdir(), **kw),
        "directory": lambda svc, d, **kw: svc.upload_directory("kb", d, **kw),
        "sync": lambda svc, d, **kw: svc.sync_directory(
            "kb",
            d,
            select=lambda path, remote: "upload" if path.name == "a.md" else "replace",
            index=False,
            **{f"upload_{name}": value for name, value in kw.items()},
        ),
    }

    @staticmethod
    def _sent(svc) -> list:
        calls = svc._session.post.call_args_list + svc._session.put.call_args_list
        return [call.kwargs["timeout"] for call in calls]

    @pytest.fixture
    def svc(self):
        svc = _make_service()
        svc._session.post.return_value = svc._session.put.return_value = _ok_response()
        svc.list_files = MagicMock(return_value=[])
        return svc

    @pytest.fixture
    def folder(self, tmp_path):
        for name in ("a.md", "b.md"):
            (tmp_path / name).write_text(name)
        return tmp_path

    @pytest.mark.parametrize("upload", _UPLOADS.values(), ids=_UPLOADS)
    @pytest.mark.parametrize(
        "given, sent",
        [({}, 300), ({"timeout": (5, 900)}, (5, 900)), ({"timeout": None}, None)],
    )
    def test_every_file_gets_the_limit(self, svc, folder, upload, given, sent):
        upload(svc, folder, **given)
        timeouts = self._sent(svc)
        assert timeouts and all(timeout == sent for timeout in timeouts)

    def test_a_changed_client_timeout_applies_unless_given(self, svc, folder):
        svc._timeout = (20.0, 900.0)
        svc.upload("kb", folder / "a.md")
        svc.upload("kb", folder / "a.md", timeout=5)
        assert self._sent(svc) == [(20.0, 900.0), 5]

    def test_a_slow_file_does_not_stop_the_batch(self, svc, folder):
        svc._session.post.side_effect = [
            requests.ConnectionError("slow"),
            _ok_response(),
        ]
        results = svc.upload_directory("kb", folder, timeout=1)
        assert [r["status"] for r in results] == ["failed", "uploaded"]

    def test_the_functional_api_passes_it_on(self, monkeypatch):
        client = MagicMock()
        monkeypatch.setattr(saia_python, "_make_client", lambda *args: client)
        saia_python.upload_to_arcana("kb", "a.md", timeout=5, overwrite=True)
        client.arcana.upload.assert_called_once_with(
            "kb", "a.md", timeout=5, overwrite=True
        )


class TestOnResultHook:
    """The per-file callback lets callers record provenance / transaction logs
    without reimplementing the upload loop (downstream consumer feedback)."""

    def test_upload_files_invokes_on_result_per_file_in_order(self, tmp_path):
        svc = _make_service()
        svc._session.put.return_value = _ok_response()
        f1 = tmp_path / "a.txt"
        f1.write_text("a")
        f2 = tmp_path / "b.txt"
        f2.write_text("b")
        seen = []
        svc.upload_files(
            "kb", [f1, f2], on_result=lambda p, e: seen.append((p, e["status"]))
        )
        assert seen == [(f1, "uploaded"), (f2, "uploaded")]

    def test_on_result_reports_failure_with_error(self, tmp_path):
        svc = _make_service()
        svc._session.put.return_value = _ok_response()
        seen = []
        svc.upload_files(
            "kb", [tmp_path / "missing.txt"], on_result=lambda p, e: seen.append(e)
        )
        assert seen[0]["status"] == "failed"
        assert "error" in seen[0]

    def test_sync_directory_invokes_on_result_for_local_files(self, tmp_path):
        svc = _make_service()
        (tmp_path / "new.txt").write_text("n")
        (tmp_path / "keep.txt").write_text("k")
        svc.list_files = MagicMock(return_value=[{"name": "keep.txt"}])
        svc.upload = MagicMock(return_value={"status": "ok"})
        svc.generate_index = MagicMock(return_value=None)
        seen = {}

        def select(path, remote):
            return "upload" if remote is None else "skip"

        svc.sync_directory(
            "kb",
            tmp_path,
            select=select,
            on_result=lambda p, e: seen.__setitem__(p.name, e["status"]),
        )
        assert seen == {"new.txt": "uploaded", "keep.txt": "skipped"}


class TestDeleteFiles:
    """ArcanaService.delete_files — batch delete by an explicit name list."""

    def test_deletes_each_name_and_returns_entries(self):
        svc = _make_service()
        svc.delete_file = MagicMock(return_value=None)
        results = svc.delete_files("my-arcana", ["a.md", "b.md", "c.md"])
        assert [r["file"] for r in results] == ["a.md", "b.md", "c.md"]
        assert {r["status"] for r in results} == {"deleted"}
        assert [c.args for c in svc.delete_file.call_args_list] == [
            ("my-arcana", "a.md"),
            ("my-arcana", "b.md"),
            ("my-arcana", "c.md"),
        ]

    def test_failure_recorded_per_file_and_continues(self):
        """A read-timeout on one name must not abort the rest — the whole
        reason this is a batch op and not a bare loop that raises."""
        svc = _make_service()

        def fake_delete(arcana, fn):
            if fn == "b.md":
                raise requests.exceptions.ReadTimeout("read timed out")
            return None

        svc.delete_file = MagicMock(side_effect=fake_delete)
        results = svc.delete_files("my-arcana", ["a.md", "b.md", "c.md"])
        by = {r["file"]: r for r in results}
        assert by["a.md"]["status"] == "deleted"
        assert by["b.md"]["status"] == "failed" and "error" in by["b.md"]
        assert by["c.md"]["status"] == "deleted"  # continued past the failure

    def test_on_result_called_with_name_and_entry(self):
        svc = _make_service()
        svc.delete_file = MagicMock(return_value=None)
        seen = []
        svc.delete_files(
            "my-arcana",
            ["a.md", "b.md"],
            on_result=lambda n, e: seen.append((n, e["status"])),
        )
        assert seen == [("a.md", "deleted"), ("b.md", "deleted")]

    def test_empty_list_makes_no_calls(self):
        svc = _make_service()
        svc.delete_file = MagicMock()
        assert svc.delete_files("my-arcana", []) == []
        svc.delete_file.assert_not_called()

    def test_name_with_path_separator_rejected_atomically(self):
        """A '/' would make the Path-based executor delete only the basename
        — refuse the whole batch up front, deleting nothing."""
        svc = _make_service()
        svc.delete_file = MagicMock()
        with pytest.raises(ValueError, match="flat"):
            svc.delete_files("my-arcana", ["ok.md", "sub/dir/bad.md"])
        svc.delete_file.assert_not_called()  # atomic — nothing deleted

    @pytest.mark.parametrize("bad", ["", ".", ".."])
    def test_name_that_changes_the_url_path_rejected_atomically(self, bad):
        svc = _make_service()
        with pytest.raises(ValueError, match="flat"):
            svc.delete_files("my-arcana", ["ok.md", bad])
        svc._session.delete.assert_not_called()


@pytest.mark.parametrize("bad", ["", ".", ".."])
@pytest.mark.parametrize(
    "call",
    [
        lambda svc, bad: svc.delete_file("kb", bad),
        lambda svc, bad: svc.download_file("kb", bad, os.devnull),
        lambda svc, bad: svc.delete(bad),
        lambda svc, bad: svc.delete(f"owner/{bad}"),
        lambda svc, bad: svc.delete_file(bad, "a.md"),
        lambda svc, bad: svc.delete_index(bad),
    ],
    ids=[
        "delete_file",
        "download_file",
        "delete",
        "delete-with-owner",
        "delete_file-arcana",
        "delete_index",
    ],
)
def test_names_that_would_address_another_url_are_refused(call, bad):
    """``DELETE …/arcana/kb/files/..`` is sent as ``DELETE …/arcana/kb/``."""
    svc = _make_service()
    with pytest.raises(ValueError, match="name"):
        call(svc, bad)
    assert svc._session.method_calls == []


class TestRecreate:
    """ArcanaService.recreate — delete + recreate-empty-with-the-same-ID."""

    def test_deletes_then_creates_same_name_without_uuid(self):
        svc = _make_service()
        svc.delete = MagicMock(return_value=None)
        svc.create = MagicMock(return_value={"name": "kb-uuid", "id": "owner/kb-uuid"})
        out = svc.recreate("owner/kb-uuid")
        svc.delete.assert_called_once_with("owner/kb-uuid")
        # name stripped of owner, UUID preserved, append_uuid OFF → same ID
        svc.create.assert_called_once_with(
            "kb-uuid", append_uuid=False, update_toml=False
        )
        assert out["id"] == "owner/kb-uuid"

    def test_create_failure_after_delete_raises_loud_apierror(self):
        """If create dies after delete already landed, the arcana is gone —
        that must surface as a loud, unambiguous error, not the raw 500."""
        svc = _make_service()
        svc.delete = MagicMock(return_value=None)
        svc.create = MagicMock(side_effect=RuntimeError("gateway down"))
        with pytest.raises(APIError, match="was DELETED but could not be recreated"):
            svc.recreate("owner/kb-uuid")
        svc.delete.assert_called_once()  # the dangerous half already happened


@pytest.mark.parametrize("overwrite", [False, True])
def test_upload_resends_the_whole_file_when_a_429_is_retried(tmp_path, overwrite):
    """``retry_mutations=True`` replays the request, so the body must be whole."""
    bodies = []

    class _Adapter(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            bodies.append(request.body)
            resp = requests.Response()
            resp.status_code = 429 if len(bodies) == 1 else 200
            resp.headers["Retry-After"] = "0"
            resp._content = b""
            resp.request, resp.url = request, request.url
            return resp

        def close(self):
            pass

    path = tmp_path / "a.md"
    path.write_text("the content")
    session = requests.Session()
    session.mount("https://", _Adapter())
    policy = RetryPolicy(jitter=(0.0, 0.0), retry_mutations=True)
    svc = ArcanaService(session, "https://example.com/v1", "k", retry=policy)
    svc.upload("kb", path, overwrite=overwrite)
    assert len(bodies) == 2
    assert all(b"the content" in body for body in bodies)


class TestCreateReportsWhatHappened:
    """A failure after the arcana was created must not read as "not created"."""

    @staticmethod
    def _service(*, post, get=None):
        svc = _make_service()
        svc._retry = RetryPolicy(on_rate_limit=False)
        svc._session.delete.return_value = _ok_response()
        svc._session.post.side_effect = [post]
        svc._session.get.side_effect = [get]
        return svc

    @staticmethod
    def _failed():
        resp = MagicMock(status_code=503, ok=False, headers={}, text="busy")
        resp.json.return_value = {"detail": "busy"}
        return resp

    @pytest.mark.parametrize("method", ["create", "recreate"])
    def test_created_but_the_owner_is_unknown(self, method):
        svc = self._service(post=_ok_response(), get=self._failed())
        kwargs = {"append_uuid": False} if method == "create" else {}
        with pytest.raises(APIError, match=r"'kb' was created, but .*busy") as info:
            getattr(svc, method)("kb", **kwargs)
        assert info.value.status_code == 503
        assert "no longer exists" not in str(info.value)

    def test_created_but_config_toml_was_not_updated(self, monkeypatch):
        details = _ok_response()
        details.json.return_value = {"owner_user_name": "owner"}
        svc = self._service(post=_ok_response(), get=details)

        def fail(*args, **kwargs):
            raise OSError("read-only file system")

        monkeypatch.setattr("saia_python.auth.add_arcana_to_config", fail)
        with pytest.raises(APIError, match=r"'owner/kb' was created, but .*read-only"):
            svc.create("kb", append_uuid=False, update_toml=True)

    def test_not_created(self):
        svc = self._service(post=self._failed())
        with pytest.raises(APIError, match="^busy$"):
            svc.create("kb")

    def test_recreate_without_an_answer_does_not_claim_to_know(self):
        svc = self._service(post=requests.exceptions.ReadTimeout("timed out"))
        with pytest.raises(APIError, match=r"DELETED.*may or may not exist") as info:
            svc.recreate("kb")
        assert "no longer exists" not in str(info.value)


@pytest.mark.parametrize("key", ["enable-tools", "arcana"])
def test_chat_keeps_retrieval_on_whatever_the_caller_passes(key):
    """Without ``enable-tools`` SAIA answers 200, but from no document."""
    svc = _make_service()
    resp = _ok_response()
    resp.json.return_value = {}
    svc._session.post.return_value = resp
    svc.chat("m", [], "owner/kb", temperature=0, seed=1, **{key: False})
    sent = svc._session.post.call_args.kwargs
    assert sent["json"] == {
        "model": "m",
        "messages": [],
        "temperature": 0,
        "seed": 1,
        "enable-tools": True,
        "arcana": {"id": "owner/kb"},
    }
    assert sent["headers"]["inference-service"] == "saia-openai-gateway"
