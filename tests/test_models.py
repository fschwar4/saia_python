"""Tests for ModelsService — list / list_raw / list_ids / list_tool_capable."""

from unittest.mock import MagicMock

import pytest
import requests

from saia_python._http import RetryPolicy
from saia_python.exceptions import AuthenticationError, RateLimitError
from saia_python.models import (
    ModelsService,
    model_id_of,
    model_ids_of,
    models_from_payload,
    probe_model_id,
)

_ENVELOPE = {
    "object": "list",
    "data": [
        {"id": "llama-3.3-70b-instruct", "object": "model", "owned_by": "saia"},
        {"id": "qwen3-coder-30b", "object": "model", "owned_by": "saia"},
    ],
}


def _service(payload):
    """Build a ModelsService whose session returns ``payload`` from GET /models."""
    session = MagicMock()
    resp = MagicMock()
    resp.ok = True
    resp.json.return_value = payload
    session.get.return_value = resp
    return ModelsService(session, "https://example.com/v1"), session


def test_list_raw_returns_envelope_not_unwrapped():
    """list_raw() keeps the OpenAI envelope (unlike list(), which unwraps to
    ``data``), and uses GET /models (not POST)."""
    svc, session = _service(_ENVELOPE)
    result = svc.list_raw()
    assert result["object"] == "list"  # envelope preserved, not unwrapped
    assert result["data"] == _ENVELOPE["data"]
    # GET /models (not POST), and carries the default timeout so it can't hang.
    session.get.assert_called_once_with(
        "https://example.com/v1/models", timeout=(10.0, 60.0)
    )


def test_list_unwraps_data_from_envelope():
    svc, _ = _service(_ENVELOPE)
    assert svc.list() == _ENVELOPE["data"]


def test_list_ids_extracts_ids():
    svc, _ = _service(_ENVELOPE)
    assert svc.list_ids() == ["llama-3.3-70b-instruct", "qwen3-coder-30b"]


def test_list_handles_bare_list_response():
    bare = [{"id": "m1"}, {"id": "m2"}]
    svc, _ = _service(bare)
    assert svc.list() == bare
    assert svc.list_raw() == bare


def test_configured_timeout_is_forwarded():
    """A custom timeout passed to the constructor reaches the GET /models call."""
    session = MagicMock()
    resp = MagicMock()
    resp.ok = True
    resp.json.return_value = _ENVELOPE
    session.get.return_value = resp
    svc = ModelsService(session, "https://example.com/v1", timeout=(3.0, 9.0))
    svc.list_raw()
    assert session.get.call_args.kwargs["timeout"] == (3.0, 9.0)


class TestModelIdOf:
    """model_id_of is the one rule for which key of an entry holds the id."""

    @pytest.mark.parametrize(
        "key", ["id", "modelId", "model_id", "model", "name", "model_name"]
    )
    def test_reads_every_known_key(self, key):
        assert model_id_of({key: "m"}) == "m"

    def test_id_wins_over_the_other_keys(self):
        assert model_id_of({"name": "display", "id": "m"}) == "m"

    @pytest.mark.parametrize("entry", ["junk", None, 7, {}, {"id": ""}, {"id": 7}])
    def test_entries_that_name_no_model(self, entry):
        assert model_id_of(entry) is None


class TestModelsFromPayload:
    """models_from_payload is the rule behind list(), sync and async."""

    def test_unwraps_the_envelope(self):
        assert models_from_payload(_ENVELOPE) == _ENVELOPE["data"]

    def test_keeps_a_bare_list(self):
        bare = [{"id": "m1"}]
        assert models_from_payload(bare) is bare

    def test_wraps_a_single_model(self):
        assert models_from_payload({"id": "m1"}) == [{"id": "m1"}]

    @pytest.mark.parametrize(
        "payload",
        [
            {"error": {"message": "upstream down"}},  # an error object with HTTP 200
            {"data": None},
            {"data": "m1", "id": "not-a-model"},
            {},
            None,
            "m1",
        ],
    )
    def test_anything_else_lists_no_models(self, payload):
        assert models_from_payload(payload) == []


class TestModelIdsOf:
    """model_ids_of is the rule behind list_ids(), sync and async."""

    def test_deduplicates_in_first_seen_order(self):
        models = [{"id": "b"}, {"id": "a"}, {"modelId": "b"}, {"name": "c"}]
        assert model_ids_of(models) == ["b", "a", "c"]

    def test_skips_entries_that_name_no_model(self):
        assert model_ids_of(["junk", None, {"id": 7}, {}, {"id": "m"}]) == ["m"]


class TestProbeModelId:
    """probe_model_id picks the model get_rate_limits() names in its probe."""

    def test_prefers_a_ready_text_model(self):
        models = [
            {"id": "img", "status": "ready", "output": ["image"]},
            {"id": "down", "status": "offline", "output": ["text"]},
            {"id": "chat", "status": "ready", "output": ["text", "thought"]},
        ]
        assert probe_model_id(models) == "chat"

    def test_listing_without_metadata_takes_the_first_id(self):
        assert probe_model_id([{"id": "a"}, {"id": "b"}]) == "a"

    def test_falls_back_to_the_first_id_when_none_fits(self):
        models = [{"id": "img", "output": ["image"]}, {"id": "down", "status": "x"}]
        assert probe_model_id(models) == "img"

    def test_skips_entries_without_an_id(self):
        assert probe_model_id(["junk", {"object": "model"}, {"id": "m"}]) == "m"

    def test_empty_listing(self):
        assert probe_model_id([]) is None

    def test_reads_the_same_id_keys_as_list_ids(self):
        models = [{"modelId": "a"}, {"model_name": "b"}]
        assert probe_model_id(models) == model_ids_of(models)[0] == "a"


# --- list_tool_capable ------------------------------------------------------


def _tool_service(answers: dict, *, retry=False) -> ModelsService:
    """A service whose probe of each model gets the next of its answers."""
    session = MagicMock()
    listing = MagicMock(status_code=200, ok=True)
    listing.json.return_value = {"data": [{"id": model} for model in answers]}
    session.get.return_value = listing
    queues = {model: list(queue) for model, queue in answers.items()}

    def post(url, *, json, timeout):
        answer = queues[json["model"]].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    session.post.side_effect = post
    return ModelsService(session, "https://x/v1", retry=retry)


def _probe_answer(
    status: int = 200, *, tool: bool = False, finish: str | None = None, **headers
) -> MagicMock:
    resp = MagicMock(status_code=status, ok=status < 400, headers=headers, text="")
    message = {"tool_calls": [{"id": "1"}]} if tool else {"content": "no"}
    choice = {"message": message, "finish_reason": finish}
    resp.json.return_value = (
        {"choices": [choice]} if status < 400 else {"detail": "refused"}
    )
    return resp


def test_list_tool_capable_waits_out_a_rate_limit():
    policy = RetryPolicy(jitter=(0.0, 0.0))
    limited = _probe_answer(429, **{"retry-after": "0"})
    service = _tool_service({"a": [limited, _probe_answer(tool=True)]}, retry=policy)
    assert service.list_tool_capable() == ["a"]


@pytest.mark.parametrize(
    "status, error", [(429, RateLimitError), (401, AuthenticationError)]
)
def test_list_tool_capable_raises_when_it_cannot_tell(status, error):
    # An empty list would read as "no model supports tools".
    service = _tool_service({"a": [_probe_answer(status)]})
    with pytest.raises(error):
        service.list_tool_capable()


def test_list_tool_capable_warns_about_a_model_it_could_not_probe(caplog):
    service = _tool_service(
        {
            "down": [_probe_answer(503)],
            "not allowed": [_probe_answer(403)],  # may concern this model only
            "silent": [requests.exceptions.ReadTimeout("no answer")],
            "refuses": [_probe_answer(400)],  # a real "no": tools are not supported
            "text only": [_probe_answer()],
            "able": [_probe_answer(tool=True)],
        }
    )
    assert service.list_tool_capable() == ["able"]
    warned = [record.getMessage() for record in caplog.records]
    assert len(warned) == 3
    assert "down" in warned[0] and "HTTP 503" in warned[0]
    assert "not allowed" in warned[1] and "HTTP 403" in warned[1]
    assert "silent" in warned[2] and "ReadTimeout" in warned[2]


def test_list_tool_capable_leaves_a_reasoning_model_room_to_think():
    # Seen 2027-01-01: qwen3.6-35b-a3b needed up to 153 tokens for the probe.
    service = _tool_service({"thinker": []})

    def post(url, *, json, timeout):
        done = json["max_tokens"] >= 153
        return _probe_answer(tool=done, finish="tool_calls" if done else "length")

    service._session.post.side_effect = post
    assert service.list_tool_capable() == ["thinker"]


def test_list_tool_capable_warns_about_a_cut_off_answer(caplog, capsys):
    # Cut off while thinking: no word on whether the model can call tools.
    service = _tool_service(
        {
            "thinks on": [_probe_answer(finish="length")],
            "cut off in the call": [_probe_answer(tool=True, finish="length")],
            "text only": [_probe_answer(finish="stop")],
        }
    )
    assert service.list_tool_capable(verbose=True) == ["cut off in the call"]
    (warning,) = [record.getMessage() for record in caplog.records]
    assert "could not probe thinks on" in warning and "cut off" in warning
    printed = capsys.readouterr().out.splitlines()
    assert "error: cut off" in printed[0]
    assert printed[2].endswith("no tools")
