"""Tests for the schemes functionality."""

import json

from schemes.schemes import schemes


def test_schemes_warmup_request(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint with warmup request."""
    # Mock the FirebaseManager
    mock_manager = mocker.MagicMock()
    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)

    request = mock_request(method="GET", args={"is_warmup": "true"})
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 200
    response_data = json.loads(response.get_data())
    assert "Warmup request successful" in response_data["message"]


def test_schemes_invalid_method(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint with invalid HTTP method."""
    # Mock the FirebaseManager
    mock_manager = mocker.MagicMock()
    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)

    request = mock_request(method="POST")
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 405
    response_data = json.loads(response.get_data())
    assert "Invalid request method; only GET is supported" == response_data["error"]


def test_schemes_missing_id(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint with missing scheme ID."""
    # Mock the FirebaseManager
    mock_manager = mocker.MagicMock()
    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)

    request = mock_request(method="GET")
    request.path = "/"  # No scheme ID provided

    response = schemes(request)

    assert response.status_code == 400
    response_data = json.loads(response.get_data())
    assert "Invalid path parameters, please provide schemes id" == response_data["error"]


def _patch_scheme_doc(mocker, data):
    mock_doc = mocker.MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = data

    mock_ref = mocker.MagicMock()
    mock_ref.get.return_value = mock_doc

    mock_manager = mocker.MagicMock()
    mock_manager.firestore_client.collection().document.return_value = mock_ref

    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)


def test_schemes_successful_fetch(mock_request, mock_https_response, mock_auth, mocker):
    """Public scheme-detail reads do not require a Firebase bearer token."""
    _patch_scheme_doc(
        mocker,
        {
            "scheme": "Test Scheme",
            "description": "Test Description",
            "eligibility": "Test Eligibility",
        },
    )

    request = mock_request(method="GET", headers={"Origin": "http://localhost:3000"})
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 200
    assert response.content_type == "application/json"
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert json.loads(response.get_data()) == {
        "data": {
            "scheme": "Test Scheme",
            "description": "Test Description",
            "eligibility": "Test Eligibility",
        }
    }
    mock_auth.assert_not_called()


def test_schemes_omits_internal_fields(mock_request, mock_https_response, mock_auth, mocker):
    """Reviewer emails and other internal fields never leave the public detail endpoint."""
    public = {
        "scheme": "Test Scheme",
        "agency": "Agency",
        "summary": "Summary",
        "description": "Description",
        "llm_description": "LLM description",
        "scheme_type": ["Financial Assistance"],
        "who_is_it_for": ["Seniors"],
        "what_it_gives": ["Cash"],
        "link": "https://example.gov.sg",
        "image": "https://example.gov.sg/logo.png",
        "planning_area": "BEDOK",
        "status": "active",
        "eligibility": "Eligibility",
        "how_to_apply": "Apply online",
        "phone": "6123 4567",
        "email": "help@example.gov.sg",
        "address": "1 Example Road",
        "service_area": "East",
        "search_booster": "keywords",
    }
    _patch_scheme_doc(
        mocker,
        {
            **public,
            "approved_by": "reviewer@example.com",
            "scraped_text": "raw source page",
            "source_entry_id": "entry-1",
        },
    )

    request = mock_request(method="GET")
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 200
    assert json.loads(response.get_data()) == {"data": public}


def test_schemes_inactive_is_not_found(mock_request, mock_https_response, mock_auth, mocker):
    """A scheme whose link check failed is unlisted, so its detail page 404s."""
    _patch_scheme_doc(mocker, {"scheme": "Dead link", "status": "inactive"})

    request = mock_request(method="GET")
    request.path = "/inactive-id"

    response = schemes(request)

    assert response.status_code == 404
    assert json.loads(response.get_data()) == {"error": "Scheme with provided id does not exist"}


def test_schemes_retired_keeps_merge_target(mock_request, mock_https_response, mock_auth, mocker):
    """Retired schemes still return status and merged_into so the site can redirect."""
    _patch_scheme_doc(
        mocker,
        {"scheme": "Old", "status": "retired", "merged_into": "new-id", "approved_by": "reviewer@example.com"},
    )

    request = mock_request(method="GET")
    request.path = "/old-id"

    response = schemes(request)

    assert response.status_code == 200
    assert json.loads(response.get_data()) == {"data": {"scheme": "Old", "status": "retired", "merged_into": "new-id"}}


def test_schemes_not_found(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint when scheme is not found."""
    # Mock the FirebaseManager and document
    mock_doc = mocker.MagicMock()
    mock_doc.exists = False

    mock_ref = mocker.MagicMock()
    mock_ref.get.return_value = mock_doc

    mock_manager = mocker.MagicMock()
    mock_manager.firestore_client.collection().document.return_value = mock_ref

    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)

    request = mock_request(method="GET")
    request.path = "/non-existent-id"

    response = schemes(request)

    assert response.status_code == 404
    response_data = json.loads(response.get_data())
    assert "Scheme with provided id does not exist" == response_data["error"]


def test_schemes_firestore_error(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint when Firestore query fails."""
    # Mock the FirebaseManager to raise an exception
    mock_ref = mocker.MagicMock()
    mock_ref.get.side_effect = Exception("Firestore error")

    mock_manager = mocker.MagicMock()
    mock_manager.firestore_client.collection().document.return_value = mock_ref

    mocker.patch("schemes.schemes.create_firebase_manager", return_value=mock_manager)

    request = mock_request(method="GET")
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 500
    response_data = json.loads(response.get_data())
    assert "Internal server error" in response_data["error"]


def test_schemes_cors_preflight(mock_request, mock_https_response, mock_auth, mocker):
    """Test schemes endpoint CORS preflight request."""
    request = mock_request(method="OPTIONS")
    request.path = "/test-scheme-id"

    response = schemes(request)

    assert response.status_code == 204
    assert response.headers.get("Access-Control-Allow-Origin") == "http://localhost:3000"


def test_similar_schemes_are_public_and_return_only_ranked_ids(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch("schemes.schemes.create_firebase_manager")
    rank = mocker.patch("schemes.schemes.similar_scheme_ids", return_value=["b", "a"])
    request = mock_request(method="GET", headers={"Origin": "http://localhost:3000"})
    request.path = "/scheme-1/similar"

    response = schemes(request)

    assert response.status_code == 200
    assert json.loads(response.get_data()) == {"data": ["b", "a"]}
    assert rank.call_args.args[1] == "scheme-1"


def test_similar_schemes_failure_hides_the_cause(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch("schemes.schemes.create_firebase_manager")
    mocker.patch("schemes.schemes.similar_scheme_ids", side_effect=RuntimeError("index missing in project x"))
    request = mock_request(method="GET")
    request.path = "/scheme-1/similar"

    response = schemes(request)

    assert response.status_code == 500
    assert "project x" not in response.get_data(as_text=True)


def test_an_unknown_path_under_a_scheme_is_rejected(mock_request, mock_https_response, mock_auth, mocker):
    mocker.patch("schemes.schemes.create_firebase_manager")
    request = mock_request(method="GET")
    request.path = "/scheme-1/other"

    assert schemes(request).status_code == 400
