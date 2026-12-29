"""Tests for ArcanaService.setup_from_directory.

These tests stub create/upload_directory/generate_index to verify the
composition behaves correctly without making any HTTP calls.
"""

from unittest.mock import MagicMock, patch

import pytest

from saia_python._http import CLIENT_TIMEOUT
from saia_python.arcana import ArcanaService


def _make_service() -> ArcanaService:
    svc = ArcanaService.__new__(ArcanaService)
    svc._session = MagicMock()
    svc._base_url = "https://example.com/v1"
    svc._arcana_base = "https://example.com/v1/arcanas/api/v1"
    svc._api_key = "test"
    return svc


@pytest.fixture
def source_dir(tmp_path) -> str:
    """A directory with one file: it is checked before the arcana is created."""
    (tmp_path / "a.md").write_text("a")
    return str(tmp_path)


def test_setup_from_directory_composes_create_upload_index(source_dir):
    svc = _make_service()
    with (
        patch.object(svc, "create") as m_create,
        patch.object(svc, "upload_directory") as m_upload,
        patch.object(svc, "generate_index") as m_index,
    ):
        m_create.return_value = {
            "name": "MyKB-abc-uuid",
            "id": "owner/MyKB-abc-uuid",
            "message": {},
        }
        m_upload.return_value = [{"file_name": "a.md", "status": "uploaded"}]
        m_index.return_value = {"index_status": "INDEXED"}

        result = svc.setup_from_directory(
            "MyKB",
            source_dir,
            pattern="**/*.md",
            update_toml=True,
            toml_label="my_kb",
            index_timeout=120,
            upload_timeout=900,
            verbose=False,
        )

    # Each component was called exactly once.
    m_create.assert_called_once_with(
        "MyKB",
        append_uuid=True,
        update_toml=True,
        toml_label="my_kb",
    )
    # upload + index use the UUID-suffixed name returned by create(),
    # not the original display name.
    m_upload.assert_called_once_with(
        "MyKB-abc-uuid",
        source_dir,
        pattern="**/*.md",
        verbose=False,
        timeout=900,
    )
    m_index.assert_called_once_with(
        "MyKB-abc-uuid",
        wait=True,
        timeout=120,
    )
    # Return shape carries all three sub-results.
    assert set(result) == {"arcana", "uploads", "index"}
    assert result["arcana"]["id"] == "owner/MyKB-abc-uuid"
    assert result["uploads"][0]["file_name"] == "a.md"
    assert result["index"]["index_status"] == "INDEXED"


def test_setup_from_directory_respects_append_uuid_false(source_dir):
    """When append_uuid=False, the create() call name flows verbatim."""
    svc = _make_service()
    with (
        patch.object(svc, "create") as m_create,
        patch.object(svc, "upload_directory") as m_upload,
        patch.object(svc, "generate_index") as m_index,
    ):
        m_create.return_value = {"name": "ExactName", "id": "owner/ExactName"}
        m_upload.return_value = []
        m_index.return_value = {"index_status": "INDEXED"}

        svc.setup_from_directory("ExactName", source_dir, append_uuid=False)

    m_create.assert_called_once_with(
        "ExactName",
        append_uuid=False,
        update_toml=False,
        toml_label=None,
    )
    m_upload.assert_called_once_with(
        "ExactName",
        source_dir,
        pattern="*.md",
        verbose=True,
        timeout=CLIENT_TIMEOUT,
    )


def test_setup_from_directory_propagates_wait_false(source_dir):
    svc = _make_service()
    with (
        patch.object(svc, "create") as m_create,
        patch.object(svc, "upload_directory") as m_upload,
        patch.object(svc, "generate_index") as m_index,
    ):
        m_create.return_value = {"name": "KB-uuid"}
        m_upload.return_value = []
        m_index.return_value = None

        svc.setup_from_directory(
            "KB",
            source_dir,
            wait_for_index=False,
            index_timeout=42,
        )

    m_index.assert_called_once_with("KB-uuid", wait=False, timeout=42)
