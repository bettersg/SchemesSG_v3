"""Partner API usage events sent to GA4."""

import re
import sys
from unittest.mock import MagicMock

import pytest
import requests
from partner import api
from utils import ga4
from utils.partner_auth import PARTNER_KEYS_COLLECTION, PartnerIdentity, hash_key


@pytest.fixture
def post(mocker, monkeypatch):
    monkeypatch.setenv("GA4_API_SECRET", "test-secret")
    monkeypatch.setenv("FB_PROJECT_ID", "schemessg-v3-dev")
    return mocker.patch.object(ga4.requests, "post")


@pytest.mark.parametrize("consumer", ["partner-a", "smoke-test-partner"])
def test_event_carries_the_key_name_endpoint_and_status(post, consumer):
    ga4.track_partner_request(consumer, "search", 200)

    post.assert_called_once()
    sent = post.call_args.kwargs
    assert sent["params"] == {"measurement_id": "G-QXYGFZZ7X6", "api_secret": "test-secret"}
    assert re.fullmatch(r"\d+\.\d+", sent["json"]["client_id"])
    assert sent["json"]["events"] == [
        {
            "name": "partner_api_request",
            "params": {"partner_id": consumer, "endpoint": "search", "status_code": 200},
        }
    ]
    assert sent["timeout"] == ga4.TIMEOUT_SECONDS


@pytest.mark.parametrize(
    "env, value, consumer",
    [
        ("GA4_API_SECRET", "", "partner-a"),
        ("FB_PROJECT_ID", "another-project", "partner-a"),
        ("GA4_API_SECRET", "test-secret", "smoke-test"),
    ],
)
def test_nothing_is_sent_when_unconfigured_or_for_smoke_keys(post, monkeypatch, env, value, consumer):
    monkeypatch.setenv(env, value)

    ga4.track_partner_request(consumer, "search", 200)

    post.assert_not_called()


def test_a_failed_send_is_logged_without_the_secret(post, mocker):
    post.side_effect = requests.ConnectionError("https://example.test?api_secret=test-secret")
    warning = mocker.patch.object(ga4.logger, "warning")

    ga4.track_partner_request("partner-a", "search", 200)

    warning.assert_called_once_with("GA4 partner event not sent: ConnectionError")


@pytest.fixture
def partner(mocker):
    """A verified partner within budget, with Firestore replaced."""
    mocker.patch.object(api, "create_firebase_manager")
    mocker.patch.object(api, "verify_partner_key", return_value=PartnerIdentity("partner-a", 600))
    mocker.patch.object(api, "check_and_increment_rate_limit", return_value=(True, 599))
    return mocker.patch.object(api, "track_partner_request")


def _request(method, path, body=None):
    req = MagicMock(method=method, path=path)
    req.get_json.return_value = body
    return req


@pytest.fixture
def search_results(mocker):
    # Stands in for partner.search, so the ranking stack is never imported.
    search = MagicMock()
    search.handle_search.return_value = {"data": []}
    mocker.patch.dict(sys.modules, {"partner.search": search})


def test_a_search_is_tracked_with_the_status_the_partner_got(partner, search_results):
    response = api.partner_api.__wrapped__(_request("POST", "/v1/schemes/search", {"query": "rent"}))

    assert response.status_code == 200
    partner.assert_called_once_with("partner-a", "search", 200)


@pytest.mark.parametrize(
    "key_fields",
    [{}, {"consumer": None}, {"consumer": 42}, {"consumer": ""}, {"consumer": " \t"}],
    ids=["missing", "null", "number", "empty", "whitespace"],
)
def test_search_with_invalid_partner_name_still_returns_results(
    key_fields, fake_firebase_manager, mocker, post, search_results
):
    raw_key = "test-partner-key"
    fake_firebase_manager.firestore_client.seed(
        PARTNER_KEYS_COLLECTION, hash_key(raw_key), {"active": True, **key_fields}
    )
    mocker.patch.object(api, "create_firebase_manager", return_value=fake_firebase_manager)
    mocker.patch.object(api, "check_and_increment_rate_limit", return_value=(True, 599))
    req = _request("POST", "/v1/schemes/search", {"query": "rent"})
    req.headers = {"X-API-Key": raw_key}

    response = api.partner_api.__wrapped__(req)

    assert response.status_code == 200
    assert response.get_json() == {"data": []}
    post.assert_not_called()


def test_a_rejected_search_is_tracked_with_its_status(partner):
    response = api.partner_api.__wrapped__(_request("POST", "/v1/schemes/search", ["not an object"]))

    assert response.status_code == 400
    partner.assert_called_once_with("partner-a", "search", 400)


def test_scheme_reads_are_not_tracked(partner, mocker):
    mocker.patch.object(api, "_handle_detail", return_value=({"data": {}}, 200))

    api.partner_api.__wrapped__(_request("GET", "/v1/schemes/abc"))

    partner.assert_not_called()
