"""Handler-level integration tests for the current agent chat endpoint."""

import json

import pytest
from agent.event_type import AgentStreamEventType
from agent.handler import agent_chat_message


def response_json(response):
    return json.loads(response.get_data(as_text=True))


def response_stream_events(response):
    chunks = response.get_data(as_text=True).strip().split("\n\n")
    return [json.loads(chunk.removeprefix("data: ")) for chunk in chunks]


def test_chat_warmup_request(mock_request, mock_https_response, mock_auth, mocker):
    graph_stream = mocker.patch("agent.handler.stream_chat_events_sync")
    request = mock_request(method="POST", json_data={"is_warmup": True})

    response = agent_chat_message(request)

    assert response.status_code == 200
    assert response_json(response)["message"] == "Warmup request successful"
    graph_stream.assert_not_called()


def test_chat_invalid_method(mock_request, mock_https_response, mock_auth):
    response = agent_chat_message(mock_request(method="GET"))

    assert response.status_code == 405
    assert response_json(response)["error"] == "Invalid request method; only POST is supported"


def test_chat_missing_message(mock_request, mock_https_response, mock_auth):
    request = mock_request(method="POST", json_data={"sessionID": "test-session"})

    response = agent_chat_message(request)

    assert response.status_code == 400
    assert response_json(response)["error"] == "'message' is required"


def test_chat_authentication_failure(mock_request, mock_https_response, mocker):
    mocker.patch("agent.handler.verify_auth_token", return_value=(False, "Invalid token"))
    request = mock_request(method="POST", json_data={"message": "test"})

    response = agent_chat_message(request)

    assert response.status_code == 401
    assert response_json(response)["error"] == "Authentication failed: Invalid token"


def test_chat_invalid_json(mock_request, mock_https_response, mock_auth, mocker):
    request = mock_request(method="POST")
    mocker.patch.object(request, "get_json", side_effect=ValueError("Invalid JSON"))

    response = agent_chat_message(request)

    assert response.status_code == 400
    assert response_json(response)["error"] == "Invalid request body"


def test_chat_generates_session_id(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch("agent.handler.uuid1", return_value="generated-session")
    mocker.patch("agent.handler.stream_chat_events_sync", return_value=iter(()))
    request = mock_request(method="POST", json_data={"message": "test", "stream": False})

    response = agent_chat_message(request)

    assert response.status_code == 200
    assert response_json(response)["sessionID"] == "generated-session"


def test_chat_successful_response(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch(
        "agent.handler.stream_chat_events_sync",
        return_value=iter(
            [
                {"type": AgentStreamEventType.TEXT, "data": {"text": "Test "}},
                {"type": AgentStreamEventType.TEXT, "data": {"text": "response"}},
            ]
        ),
    )
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": False},
    )

    response = agent_chat_message(request)

    assert response.status_code == 200
    body = response_json(response)
    assert body["response"] is True
    assert body["message"] == "Test response"


def test_chat_streaming_response(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch(
        "agent.handler.stream_chat_events_sync",
        return_value=iter([{"type": AgentStreamEventType.TEXT, "data": {"text": "Hello"}}]),
    )
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": True},
    )

    response = agent_chat_message(request)

    assert response.status_code == 200
    assert response.mimetype == "text/event-stream"


def test_chat_stream_preserves_event_order_and_ends_with_done(
    mock_request, mock_https_response, mock_auth, mocker
):
    mocker.patch(
        "agent.handler.stream_chat_events",
        return_value=iter(
            [
                {
                    "type": AgentStreamEventType.STATUS,
                    "data": {"phase": "started", "label": "Searching"},
                },
                {"type": AgentStreamEventType.TEXT, "data": {"text": "Found help."}},
                {
                    "type": AgentStreamEventType.SCHEMES_UPDATE,
                    "data": {"schemes": [{"scheme_id": "scheme-1"}]},
                },
                {"type": AgentStreamEventType.DONE, "data": {}},
            ]
        ),
    )
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": True},
    )

    response = agent_chat_message(request)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-cache"
    assert response.headers["Content-Type"].startswith("text/event-stream")
    assert response_stream_events(response) == [
        {
            "type": "status",
            "data": {
                "phase": "session_started",
                "sessionID": "test-session",
                "label": "Session started",
            },
        },
        {"type": "status", "data": {"phase": "started", "label": "Searching"}},
        {"type": "text", "data": {"text": "Found help."}},
        {
            "type": "schemes_update",
            "data": {"schemes": [{"scheme_id": "scheme-1"}]},
        },
        {"type": "done", "data": {}},
    ]


def test_chat_stream_cancellation_closes_agent_events(
    mock_request, mock_https_response, mock_auth, mocker
):
    cancelled = False

    def agent_events():
        nonlocal cancelled
        try:
            yield {"type": AgentStreamEventType.TEXT, "data": {"text": "Hello"}}
            yield {"type": AgentStreamEventType.DONE, "data": {}}
        finally:
            cancelled = True

    mocker.patch("agent.handler.stream_chat_events", return_value=agent_events())
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": True},
    )

    response = agent_chat_message(request)
    stream = iter(response.response)
    next(stream)
    next(stream)

    response.close()

    assert cancelled is True


@pytest.mark.parametrize(
    ("body", "scheme_id"),
    [({"schemeID": " taxi "}, "taxi"), ({}, ""), ({"schemeID": None}, "")],
)
@pytest.mark.parametrize("stream", [True, False])
def test_chat_passes_on_the_scheme_whose_page_a_message_came_from(
    mock_request, mock_https_response, mock_auth, mocker, body, scheme_id, stream
):
    events = mocker.patch("agent.handler.stream_chat_events", return_value=iter(()))
    request = mock_request(method="POST", json_data={"message": "like this", "sessionID": "s1", "stream": stream, **body})

    agent_chat_message(request).get_data()

    events.assert_called_once_with(input_text="like this", session_id="s1", scheme_id=scheme_id)


def _wrapped_timeout() -> Exception:
    # An LLM client timeout reaches the handler wrapped, as telemetry classifies it.
    err = RuntimeError("model call failed")
    err.__cause__ = TimeoutError("read timed out")
    return err


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError("turn exceeded 50s"), "timeout"),
        (_wrapped_timeout(), "timeout"),
        (RuntimeError("Agent failed"), "error"),
    ],
)
def test_chat_stream_failed_turn_ends_with_error_event(
    mock_request, mock_https_response, mock_auth, mocker, error, reason
):
    """#528: a turn that fails mid-stream tells the client, instead of ending with no reply."""
    closed = False

    def agent_events():
        nonlocal closed
        try:
            yield {"type": AgentStreamEventType.TEXT, "data": {"text": "Partial"}}
            raise error
        finally:
            closed = True

    mocker.patch("agent.handler.stream_chat_events", return_value=agent_events())
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": True},
    )

    events = response_stream_events(agent_chat_message(request))

    assert events[-2:] == [
        {"type": "text", "data": {"text": "Partial"}},
        {"type": "error", "data": {"reason": reason}},
    ]

    assert closed is True


def test_chat_runtime_error(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch(
        "agent.handler.stream_chat_events_sync",
        side_effect=RuntimeError("Agent error"),
    )
    request = mock_request(
        method="POST",
        json_data={"message": "test", "sessionID": "test-session", "stream": False},
    )

    response = agent_chat_message(request)

    assert response.status_code == 500
    assert response_json(response)["error"] == "Internal server error"


def test_chat_options_request(mock_request, mock_https_response, mocker):
    expected = mock_https_response("", status=204)
    preflight = mocker.patch("agent.handler.handle_cors_preflight", return_value=expected)
    request = mock_request(method="OPTIONS")

    response = agent_chat_message(request)

    assert response is expected
    preflight.assert_called_once_with(request)
